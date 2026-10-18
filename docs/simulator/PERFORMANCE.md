# bloonsim performance

Current status and plan: section 9, "Plan (2026-10-17)" (`NATIVE_TOWERS = False` on main: towers run on Python).

Status: 2026-10-14, branch `cppsync` (C++ core synced with main 162d20a + `hooks`, ABI 4). Goal: at least 1000× real time (60,000 ticks/s) in mid-game, plus a fast clone/fork, for search and training. Chosen approach: C++ hot loops under Python. The Python engine stays the reference, and the C++ core must be bit-identical to it.

**Where it stands:**
- Mid-game simulation is **~2.7–3× faster**: 1.0–1.5k → 2.6–4.4k ticks/s without players (park rollouts, rounds 3–15).
- Clone is 0.2–0.5 ms on both cores (was 3–8 ms before the log sharing).
- That is still **~15–20× short of 60k ticks/s**. Section 6 explains why the remaining time cannot be removed loop by loop, and what it takes to get there.
- Between the RE merges and this sync, main ran on Python only: an ABI-3 build is ignored (`core.ABI = 4`). The "py" columns below are therefore what main ran at before this sync.

## 1. Build, switch, run

```
python tools/build_core.py          # clang++ -O2 -ffp-contract=off, then an FMA scan of the binary and an import test
python tools/bench_sim.py match --map park --rounds 15 [--core py|cpp] [--phases] [--profile] [--rollout 600]
python tools/bench_sim.py dense [--dense-round 28] [--core py|cpp] [--phases] [--profile]
python -m pytest -q tests/fast      # differential tests (skip when the extension is not built); -m slow for long ones
```

Run each through `tools/venv_run.py <worktree>`.

**Build output:** `bloonsim/_ccore.cpython-*.so`. It is git-ignored.

**Core choice, per match:**
1. `MatchConfig.core = "py" | "cpp"`;
2. else the env var `BLOONSIM_CORE`;
3. else `cpp` when the extension is built.

Notes on the switch:
- A missing or stale build (ABI mismatch, `bloonsim/core.py`) falls back to Python.
- `MatchConfig.core` is excluded from `__eq__` and from `state_digest`, so the two cores produce identical digests.
- The pure helpers `f32` and `row_of` use C whenever the extension is built. They keep Python only if `BLOONSIM_CORE=py` is set at import, which gives a pure-reference benchmark.

## 2. Measurements

Machine: Apple Silicon (arm64), Python 3.14, numpy 2.5. Seed 13, scripted `meta` vs `meta`, players decide every 6 ticks (as in the goldens). "Rollout" means: fork at a round start, then step 600 ticks with no players (the search use case).

2026-10-14 (main 162d20a + hooks, the engine after 46b8e47 / WS9 / RE-*; the meta strategy now differs from 10-13):

| Scenario | py (reference) | cpp | Speed-up |
|---|---|---|---|
| park, rounds 0–15, players included | 1,155 ticks/s | 2,550–2,650 ticks/s | 2.2× |
| hydro_dam, players included (the match ends in round 13) | 1,270 ticks/s | 2,950 ticks/s | 2.3× |
| mine (underground links), rounds 0–15, players included | 1,120 ticks/s | 2,660 ticks/s | 2.4× |
| park rollouts, round 1 | 5,000 ticks/s | 12,300 ticks/s | 2.5× |
| park rollouts, rounds 2–6 | 1,460–3,200 ticks/s | 4,340–8,340 ticks/s | ~2.9× |
| park rollouts, rounds 9–15 | 960–1,520 ticks/s | 2,560–4,170 ticks/s | ~2.7× |
| dense: park round 28, 12 towers, 202 bloons at peak, sends queued | 740 ticks/s | 2,280 ticks/s | 3.1× |
| clone, park rounds 1–16 | 0.22–0.45 ms | 0.22–0.46 ms | — |
| clone, dense | 0.49 ms | 0.46–0.48 ms | — |

2026-10-13 (branch `fast`, the engine before the RE merges), for reference:

| Scenario | py (reference) | cpp | Speed-up |
|---|---|---|---|
| park, rounds 0–15, players included | 990 ticks/s | 2,260–2,300 ticks/s | 2.3× |
| hydro_dam, rounds 0–15, players included | 1,030 ticks/s | 2,300 ticks/s | 2.2× |
| park rollouts, rounds 2–6 | 1,220–1,900 ticks/s | 3,650–5,700 ticks/s | ~3× |
| park rollouts, rounds 9–15 | 770–1,140 ticks/s | 2,100–3,200 ticks/s | ~2.8× |
| dense: park round 28, 12 towers, 194 bloons at peak, sends queued | 600 ticks/s | 1,980 ticks/s | 3.3× |
| clone, round 12 of the park match | 7.2 ms (before log sharing) | 0.5 ms | 14× |
| clone, dense | 3.9 ms (before log sharing) | 0.6 ms | 6.5× |

The clone speed-up applies to both cores; it comes from Python-side sharing (section 4).

### 2.1 Hotspots of the Python reference (baseline)

Per-phase wall time, park rounds 0–15 (`--phases`), 2026-10-14. Players account for the rest of the wall (~16%).

| Phase | µs/tick | Share of wall |
|---|---|---|
| TOWERS (targeting + weapon state machine) | 354 | 41% |
| BLOONS (statuses, move, pops, grid) | 236 | 27% |
| TASKS (projectiles, timers) | 105 | 12% |
| ROUND_SPAWNING | 11 | 1.3% |
| all other phases | 19 | 2% |

Dense scenario: TOWERS 736, BLOONS 372, TASKS 207 µs/tick (55/28/15%). (2026-10-13: park TOWERS 468, BLOONS 273, TASKS 109; dense 1012 / 467 / 198.)

cProfile, park rounds 0–15 (cumulative time, 40.7 s profiled; 2026-10-13, before the ports):

| Function | Cumulative | Notes |
|---|---|---|
| `weapons.find_weapon_target` | 14.0 s (34%) | 237k calls; one scan per weapon per tick |
| `targeting.rows_in_range` | 5.5 s | eligibility masks plus the range test, over every grid row |
| `targeting._eligible` → `status.untouchable_mask` | 3.8 s → 3.1 s | per-row Python generator over `engine_flags` |
| `f32` (struct pack/unpack) | 3.6 s | 7.1M calls |
| `status.tick_statuses` | 3.7 s | Bloonchipper shred / MoveOnCurve, every tick |
| `bloons.process_bloons` (self) + `paths.positions_at` | 1.1 s + 1.5 s | numpy call overhead on small arrays |
| `targeting.build_grid` | 1.5 s | `lexsort` per tick per side |
| `projectiles._collide` | 2.1 s | candidates, masks, segment test |
| `targeting.apply_filter` (dense) | 14% of the dense run | per-row `filter_accepts` with `StatusEffect` lists |
| `match.observation.build_observation` + `sends.quote` | 4.0 s + 2.0 s | player side, not the simulator |

### 2.2 Hotspots with the C++ core

Park rounds 0–15, per-phase wall time (2026-10-14; 10-13 values in brackets):

| Phase | µs/tick |
|---|---|
| BLOONS | 105 (114) |
| TOWERS | 98 (119) |
| TASKS | 35 (42) |
| everything else | 20 (25) |

That totals ~258 µs/tick, or about 3.9k ticks/s for the simulator alone. Dense scenario: BLOONS 174, TOWERS 166, TASKS 74 µs/tick (10-13: 204 / 208 / 63).

cProfile of the dense scenario with the C++ core: `_move_cpp` is ~70% of BLOONS, and most of that is the Python status seam (`tick_statuses` with Bloonchipper shred / MoveOnCurve, ~10 µs per status bloon) plus the per-tick `sorted(set(statuses) | set(engine_flags))` walk. `find_weapon_target` → `select_target` → `target_scan` costs ~11 µs per call, of which the C++ scan is ~1.5 µs.

What is left is Python per-object work:
- **Weapon state machine and parameter lookups** (`process_weapon`, `weapon_camo`, `tower_field`, `gd.resolved`, `modifiers.effective_value`): ~5–10 µs per weapon per tick.
- **Status ticking** (`tick_statuses`, Bloonchipper shred/curve): ~10–20 µs per status bloon.
- **Projectile processing** (`process_projectile`, `_move_*`).
- **Pops** (`_pop`, `on_pop`).
- **Phase dispatch.**

## 3. What is ported

All ports live in `bloonsim/cpp/ccore.cpp` (a CPython extension that uses the numpy C API). Each is a branch at the top of its Python reference, which stays unchanged.

| Kernel | Python reference | C++ function |
|---|---|---|
| Leak test | `engine.bloons.process_bloons` | `bloons_leak` |
| Speed (base × status factor, or the per-status float32 chain from Python; ZOMG floor, late ramp), Euler step, path interpolation, underground (`(lo, hi]` for the "node_only" span, else `[lo, hi)`), regrow timers, the to-do rows | `process_bloons` (vectorized part) + `RuntimeRoute.positions_at` / `underground_mask` | `bloons_move` (+ `make_routes`) |
| Spatial grid: cell keys, overflow when `Radius > min(cellW, cellH)`, `lexsort(row, -rbe, distToEnd, key)` | `engine.targeting.build_grid` | `build_grid` |
| Weapon FindTarget: eligibility (alive / popped / camo / underground / engine flags), range test, TargetingFilter (types, statuses, Camo/Regen columns), First / Last / Close / AnyInRange / Strong / Any / Manual* | `rows_in_range` + `apply_filter` + `find_target` (new `targeting.select_target` wraps all three) | `target_scan` |
| `rows_in_range` (also used by tasks / projectiles) | `targeting.rows_in_range` | `target_scan(mode=rows)` |
| Projectile broad phase plus narrow prefilter: cell window, overflow list, masks (underground always rejected), circle test, then `CircleToLine` along the sweep | `projectiles._collide` (lines before the per-bloon loop, now `_collide_loop`) + `projectiles.circle_to_line` | `collide_rows` |
| Single-distance path lookups (spawns, children, curves) | `RuntimeRoute.position_at` (+ new `point_at`) | `route_point` |
| float32 rounding | `bloonsim.f32.f32` (struct) | `f32` |
| Bloon row by id | `targeting.row_of` | `row_of` |

Some things still run in Python inside these phases:
- the status seam (`tick_statuses`, `regrow_rate`), at its original place: after the leak test, before the move;
- the resolution loop (leak / pop / regrow);
- the per-bloon collision loop (`on_collision`, hit memory);
- Arc and unknown target modes (scanned in C++, picked in Python);
- target scans whose origin differs from the range centre (aircraft weapons with their own position);
- weapon target selection on a field with the analysis hook `SideState.target_exclude_types` set (`core.use_cpp_targeting`; the range rows still come from C++);
- `TargetingFilter` shapes that `compile_filter` does not model (e.g. a string instead of a list);
- everything from the WS9 / RE work that is not one of the kernels above: aircraft flight, homing (`Target` movement, `side.homing`), Bloon Trap / RBE pool, Cobra Bloon Adjustment, collectables, weapon control and fire modifiers, breadth-first `_pop_recursive`, regrow lineage. They call the ported kernels (`rows_in_range`, the grid) but their own logic stays Python.

**Speed chain.** For bloons with 2+ speed statuses, `bloons._move_cpp` passes `ov_has_s=True, ov_s=st.scale_speed(float(speed_table[type]))` (the float32 chain of `StatusTick.scale_speed`), which replaces `base × factor` in `bloons_move`. The ZOMG floor and the late ramp then apply as in the reference.

**ABI.** `ccore.cpp` exports `ABI`; `bloonsim/core.py` ignores a build whose ABI differs (warning, Python core). ABI 4 (2026-10-14 sync with main 162d20a): `make_routes` takes the per-route `underground_left_open` flags, `build_grid` tests `min(cellW, cellH)`, `collide_rows` uses CircleToLine.

## 4. Clone and fork

`snapshot.clone_state` is still a pickle round trip, except for three things that are now shared instead of copied:
- the two append-only logs of frozen records, `events` (Event) and `action_results` (ActionResult);
- the frozen `MatchConfig`.

The clone gets new lists that hold the same immutable objects. These logs grow all match long and were ~90% of the clone time: 4.6 ms + 1.9 ms of 7.2 ms at round 12.

`clone_state_pickle` keeps the full reference. `tests/fast/test_fast_clone_equals_pickle_clone` checks:
- the two clones have equal digests;
- stepping both in lockstep keeps them equal;
- the original is left untouched.

What remains (~0.3–0.6 ms):
- Pickling the bloon table: about 20 numpy columns at ~3 µs each.
- `statuses`: ~6 µs per `StatusInstance`, because of its `params` dict.
- Towers and live tasks.

A clone that is "a few memcpys" needs the state itself in C++ (section 6).

## 5. Exactness

**float32 operations.** Every float32 operation is written in the same order as the numpy/f32 reference, one rounding per operation. Examples: `dx*dx + dy*dy` is two products then a sum; `x0 + (x1-x0)*t` is three operations.

**No fused multiply-add.** The library is built with `-ffp-contract=off` and without fast-math. arm64 contracts `a*b+c` into `fmadd` by default. `tools/build_core.py` disassembles the library and refuses to keep it if it finds any FMA instruction (`fmadd/fmsub/fnmadd/fnmsub/fmla/fmls`, x86 `vfmadd*`). A probe confirmed that the scan catches contracted code.

**Conversions.**
- Python `double` → float32 goes through `(float)x`, round-to-nearest-even, the same as `np.float32(x)` and `struct.pack('<f')`.
- C `f32` raises `OverflowError` for finite overflow, like `struct`.
- float → int64 cell indices use the C cast, the same as numpy's `astype` on this machine (arm64 `fcvtzs`).

**Ordering.**
- numpy `lexsort` keys are reproduced as comparators, NaN last, ties by index.
- `searchsorted` left/right map to `lower_bound` / `upper_bound`.
- Close mode keeps the last minimum (`flatnonzero(d2 == min)[-1]`).
- No RNG is used in the ported loops. Iteration is always vector order or grid scan order.

**No hidden state.** The C++ functions read the BloonTable numpy columns and write results in place, or return new arrays. Route packs and compiled filters are caches of static data (GameData-derived), keyed by object identity.

## 6. Why 60k ticks/s needs the whole tick in C++

At 60k ticks/s a tick has 16.7 µs for both fields. The Python engine spends that much in fixed overhead alone:
- 26 phase calls per tick;
- one `StepContext`;
- the per-tower and per-weapon Python calls.

Then there is ~5–10 µs per weapon per tick of state-machine and parameter lookups, ~10–20 µs per status bloon, and ~5 µs per projectile. A mid-game field has ~10 weapons, tens of statuses and tens of projectiles per side. Even with every loop body in C++, crossing from Python to C++ per object (~0.1–0.5 µs with attribute access) and keeping the state in Python objects caps the core at roughly 5–10k ticks/s.

The route to ≥ 60k ticks/s, in stages:

### 6.1 C++-owned state

A `State` struct of flat arrays. Clone is then `memcpy` per array, about 50–100 µs → ~10 µs:
- **bloons:** the current columns, plus per-bloon status slots. A fixed small table per bloon: bit, remaining, layers, speed scale, damage rate, DoT timer, source tower/player, plus a typed union for Shred/Curve/MultiLayer params instead of `params` dicts.
- **hit rings:** a 20-entry ring per bloon; MOAB ancestors as a 16-entry ring.
- **towers and weapons:** an SoA of weapon timers, phase, target, aim, ammo, shot counts, sequence positions.
- **modifier stacks:** an array per tower, with a cached "effective value" per stat and a version counter.
- **live tasks:** a projectile pool (position, heading, speed, pierce, flags, movement union, hit-MOAB list) plus timed tasks.
- **spawner queue, round manager, economy, power trackers, network message queue, RNG states:** all plain ints and floats.

### 6.2 Static data compiled once per GameData

- `ResolvedTower` → a weapon table (cooldown, fire delay, range, flags, compiled filter);
- task trees → a flat task program the C++ interpreter walks;
- bloon tables;
- route packs.

GameData stays the source; C++ never reads the JSON.

### 6.3 The whole tick in C++

`Match.step(n)` makes one call into C++. Python handles:
- applying actions;
- observations, through an exporter that builds the Python `MatchState`/Observation views;
- the bot, the UI and tests.

### 6.4 Differential harness

The same as `tests/fast`. Export the C++ state to a `MatchState` every N ticks and compare `state_digest` against the Python reference. The goldens stay authoritative.

### 6.5 Order of work (most stable first)

1. bloons and paths;
2. grid and targeting;
3. the weapon state machine;
4. projectiles and collision;
5. statuses;
6. tasks and modifiers;
7. powers, spawning and rounds.

Each stage keeps the Python fallback for what is not yet ported. That needs a two-way state bridge until the last stage, and it is the expensive part.

**The constraint is churn.** Stages 3–6 are exactly where reverse engineering is still landing (projectiles, targeting, tasks, statuses). Every behaviour change there has to be written twice: once in the Python reference and once in C++. The practical options:
1. freeze or slow RE changes in a subsystem once it is ported; or
2. make the C++ port the last step of each RE change, with the differential tests as the gate.

## 7. Differential tests (`tests/fast`)

**Default run** (~45 s):
- core selection;
- the digest ignores the core;
- C `f32` against `struct`: 25k values, including ties, subnormals and overflow;
- `row_of`;
- `route_point` against numpy on every route of every map;
- py vs cpp digests every 60 ticks for 3 scripted matches (park and hydro_dam meta vs meta, park easy vs meta_v0, 5 rounds);
- the tower zoo: all 22 loadout towers (MonkeyAce and HeliPilot with their aircraft included), two upgrade paths each (3/1 and 1/3), round 25 plus a full send queue, digests every 30 ticks;
- the tier-4 zoo: the same towers at 4/2 and 2/4 (Bloon Trap, MOAB Assassin, Spectre, Apache Dartship, Tempest Tornado, Summon Phoenix, ...);
- the underground zoo on `mine` and `interchange` (node_only spans): aircraft + homing (HeliPilot, MonkeyAce, MonkeySub), Bloonchipper + Engineer + Ninja, Cobra + Glue + Ice, at tier 4. It asserts that underground bloons, aircraft and homing projectiles actually occurred;
- the speed chain: Cobra + Glue + Ice at tier 4 with Bloon Boost used by both players; it asserts that rows with 2+ speed statuses occurred;
- the analysis hooks: a zoo with `target_exclude_types` / `damage_exclude_types` set on both fields;
- the grid arrays;
- 800 random target selections (every mode, filters, ranges);
- 1000 random projectile collision prefilters;
- fork lockstep;
- fast clone against pickle clone;
- the three golden matches under both cores, against `golden_digests.json`.

**`-m slow`:** rounds 10–15 on park, hydro_dam, mine and interchange with six strategy pairs; the zoo at round 32 on park and round 20 on hydro_dam; the tier-4 zoo with Bloon Boost at round 30 on mine, 25 on interchange and 35 on park; all zoos for 1200 ticks.

**Goldens.** The stored goldens were stale on main: the implementation set changed when BloonChipperSuck landed, so all three were skipped. New "complete" goldens were generated from the unmodified HEAD reference (`git archive` of the commit before any port). Both cores reproduce them.

`tests/ws7/test_ws7_meta_strength.py::test_meta_survives_standard_early_eco[eco_rush-shipwreck]` (135 lives) and `[eco_rush-hydro_dam]` (113 lives) fail with the same lives on both cores (2026-10-14). These are strategy-strength issues, not core issues.

**Fresh checkout.** Without a build, or with a build whose ABI is not `core.ABI`, `core.available()` is False (a stale build also gets a `RuntimeWarning`). Matches configured with `core="cpp"` then run on Python, and `tests/fast` skips the differential tests.

## 8. Full-tick engine (`bloonsim._cfull`, branch `fulltick`)

Section 6, being built. The whole tick runs in C++ on C++-owned state; Python imports / exports a `MatchState`.

**Layout.**
- `bloonsim/cpp/full/`: a unity build (`fullsim.cpp` includes `fs_io.cpp`, `fs_bloons.cpp`, `fs_round.cpp`, `fs_match.cpp`; shared types in `fs.h`). Module `bloonsim._cfull`, its own ABI (`bloonsim.fast.ABI`). `python tools/build_core.py` builds both extensions (`--only full` for this one); the same FMA scan applies.
- `bloonsim/fast/static.py`: GameData → `_cfull.Data` (bloon table, rules, rounds with their precomputed wave timings, sends, powers, routes per map side). Memoized per GameData.
- `bloonsim/fast/bridge.py`: `check_supported(ms, gd)` (None or the reason), `to_sim` (import), `export_into` (export **in place**: same `PlayerState` / `SideState` objects, events and action results appended to the logs).
- `bloonsim/fast/drive.py`: `Match.step` for `MatchConfig.core == "cpp_full"`.
- `bloonsim/fast/rollout.py`: `Rollout`, the search stepper.

**State.** Bloon columns are `std::vector`s; per-bloon dicts (statuses, hit rings, ancestors, regrow history ...) are sparse columns with a global insertion stamp, so the export reproduces Python dict insertion order exactly (`state_digest` hashes dicts in order). Python values that are only passed through (loadouts, action objects, status / modifier params) are kept as refcounted objects or a small `Val` variant. `Sim.clone()` is a C++ copy constructor.

**Exactness.** As section 5: float32 operations as C `float` operations in reference order, Python floats as `double`, NEP-50 scalar promotion reproduced, Python `%` / `max` / `min` semantics, same libm. Freeplay rounds, the round RNG and the RNG streams (SplitMix64, MINSTD) are ported.

**Opt-in, with automatic fallback.**
- `MatchConfig.core = "cpp_full"` (or `BLOONSIM_CORE=cpp_full`): `Match.step(n)` imports the state, runs the ticks in C++ in chunks ending at the digest ticks, and exports after each chunk. A tick the C++ engine cannot run runs on the Python engine (hot loops in C++, as `"cpp"`): a state with something unsupported (`check_supported`), or a due action other than SendBloons / a Bloon-category ActivatePower. The Python default (`py` / `cpp`) is unchanged.
- `bloonsim.fast.Rollout(state, gd)`: a private copy whose live state stays in C++ between calls (`step`, `submit`, `clone`, `lives`, `cash`, `queued_against`, `sent_alive`, `poll_results`, `state` exports on demand). It falls back to Python per tick the same way and goes back to C++ when the state is supported again.
- `analysis.run_fork` runs on a `Rollout` when the extension is built (`analysis._core.use_fast_forks`; `BLOONSIM_ANALYSIS_FAST=0` turns it off; phase overrides force the Match path). Identical `ForkResult`s are tested.

**Stage 1 (done): bloons, spawning, rounds, cash, network, sends, Bloon Boost.** Native: NETWORK, ROUND_START_TIMERS, BLOONS (leak, statuses with the generic expiry path, BloonSpeedBoost, speed chain, ZOMG floor, late ramp, move, underground, regrow timers, pops of leaked / regrown bloons with children placement, regrow lineage), ROUND_SPAWNING (natural, freeplay, sent waves, spawn modifiers), ROUND_END_CHECK, INCOME, PROFILE, END_CHECK, sends (`buy_send`) and Bloon Boost (`activate_power`, `ApplyBloonSpawnModifier`). Unsupported, so Python: any tower, live task, homing projectile, status other than BloonSpeedBoost, engine flag, non-default `UnknownsConfig` (other than `network_latency_s`), message kinds other than the stage-1 ones, every other action.

Measurements (`tools/bench_sim.py idle`, park, natural round 28 plus 5 queued sends per field and Bloon Boost on both, no towers, 6000 ticks; same digests on all four):

| Engine | ticks/s |
|---|---|
| `Match(core="py")` | 10,800 |
| `Match(core="cpp")` (hot loops) | 37,400 |
| `Match(core="cpp_full")` (chunked import / run / export) | 541,000 |
| `Rollout` (state stays in C++) | 704,000 |
| clone: `clone_state` / `Rollout.clone` | 0.24 ms / 0.026 ms |

Idle fields over whole matches (7 maps, 45,000 ticks, 400 sends and 7 Bloon Boosts submitted, digests every 60 ticks): Python 4.4–9.6 s, C++ 0.09–0.21 s.

**Tests** (`tests/fast/test_full_tick.py`): digest-equal every 60 ticks against `core="py"` for idle matches with sends and Bloon Boost (park and mine by default; all 7 competitive maps for 45,000 ticks with `-m slow`), freeplay past the last file round (slow), the game-over tick, scripted matches that place towers (C++ until the first tower, Python after it), import → export round trip, Rollout lockstep with a Python match and with its clones, the Python fallback inside a Rollout, and `analysis.run_fork` fast vs reference on idle and tower states.

**Stage 2a (done): towers, weapons, targeting, the grid, Forward projectiles, Damage / MultiFire / AoE.** New file `fs_towers.cpp` (ports of `engine.towers`, `weapons`, `targeting`, `projectiles`, `tasks.core`, `damage`). Tower specs are compiled once per (GameData, type, upgrade sequence) from the `ResolvedTower` into C++ `TowerSpec` / `WeaponSpec` / `TaskNode` trees (`fast.static.ensure_spec`; a spec using anything not ported raises `SpecUnsupported` and the field stays on Python). Native: TOWERS (weapon phases, windup / cooldown, sequence groups, rotate-to-face, camo / spotter), targeting modes First / Last / Strong / Close / AnyInRange / Arc / global with filters and exclusions, the per-tick spatial grid (built where Python builds it), TASKS for Forward / still projectiles (collision once / continual, hit-memory ring, pierce, lifetime, cutoff, keep-on-screen, termination tasks, round-end removal / growth), Damage (immunities, frozen, stats), MultiFire, AoE (sorted by RBE then distance), CLEAN_TARGETS, round-start / round-end weapon and task hooks, Monkey Town eco, tower RNG reseeding. The projectile private dict is rebuilt in Python's key order so digests match.

Supported towers today (all low/mid tiers that compile): Dart Monkey, Tack Tower, Dartling Gun, Super Monkey, Monkey Buccaneer (tiers 0–3 / 0–1 where no other feature is used). Everything else falls back per tick, by first reason in the compiled specs: MultiLayerDamage / statuses (Bomb, Ice, Glue, Sniper), TowerModifier (Village, Tower Boost), Collectable (Banana Farm), Target movement (Ninja, Sub, Apprentice), MotionCurve (Boomerang, Spike Factory), UseBloonStore (Bloonchipper), RandomFire (Mortar, Engineer), ForwardFiring, aircraft (Heli, Ace), and tower flags other than sequence / rotation ones.

Measurements (`tools/bench_sim.py zoo`, park, round 25, Dart / Tack / Super tier 2 on both sides, 1800 ticks; same digests):

| Engine | ticks/s |
|---|---|
| `Match(core="py")` | 359 |
| `Match(core="cpp")` (hot loops) | 1,090 |
| `Rollout` (full tick in C++) | 18,400 |
| clone: `clone_state` / `Rollout.clone` | 0.69 ms / 0.063 ms |

Other zoos (scratch, 1800 ticks, digest-equal): Dart / Tack / Super on hydro_dam 443 vs 22,300 ticks/s; Dartling / Buccaneer / Dart on the_rift 324 vs 20,500; Tack / Super / Dartling on mine 287 vs 10,900. The 60k target is reached for idle fields but not yet for busy tower fields; the hot spots left are per-call allocations (candidate vectors in targeting and collision, the projectile private dict built per spawn as a generic `Val` dict) and should come down with pooled scratch buffers and a typed projectile record exported to the dict only on export.

**Tests** add `test_native_tower_zoo` (two zoos for 600 ticks, digest-equal every 10 ticks; under `-m slow` four zoos for 3600 ticks with Bloon Boost, every 30 ticks, and the Rollout must never fall back), plus the per-tower fallback (a zoo with an unsupported tower runs every tick on Python and returns to C++ once the field is supported).

**Next (stage 2b):** MultiLayerDamage / RBE statuses (Bomb), TowerModifier (Village aura, Tower Boost), Red Hot Spikes, Ice / Glue / Stun statuses, Target / MotionCurve / GoToTarget movements, timer tasks (ShotDelay, AoE Duration, TimerFire), Collectables, aircraft; then the rare behaviours (stage 3), and allocation-free hot paths. (Superseded by the plan below.)

## 9. Plan (2026-10-17)

Source: `docs/review/strategic_review_2.md` §2.4 and `docs/ROADMAP.md` Phase C (items C1-C7 there, with "done when"
criteria).

**Status on main (2026-10-17):** `bloonsim/fast/bridge.py` sets `NATIVE_TOWERS = False` (since the real-trace
verification; checked in `36e50b4`). Every state with a tower or a live task, and every Sandbox match, runs the
Python tick; only bloons, spawning, rounds, cash, sends and Bloon Boost run natively. The stage 1 idle-field numbers
(541k / 704k ticks/s) therefore do not describe any match with towers, and the stage 2a tower port (five towers at
low tiers) predates the 2026-10-17 trace fixes (`engine_semantics.md` "Verified against real trace 2026-10-17").

**Decisions:** the C++ engine is exact to the game. The Python engine stays the spec, verified by real traces; the
C++ engine targets a frozen semantics snapshot. float32 semantics are kept exactly; no fixed point, no SoA layout
for towers or projectiles (counts are tens), no more work on the `_ccore` hot-loop kernels, no libm work
(double-rounded trig stays).

**Order of work:**
1. **C1 Semantics snapshot.** Branch pointer `semantics-v1` on main after the repository cleanup. The C++ engine
   targets it; the pointer moves only when a trace-verified engine change lands; every engine commit is gated on
   `tests/fast`.
   - Pointer moves: 2026-10-17 → `02d7afa` (goldens for `e07945b`, ROADMAP A4 / G4: a sent wave arriving in an
     empty queue ticks in its arrival tick, verified on the Battles TV trace `btdb_20261017_164552_swamp_Arena_m1`;
     ported to `fs_round.cpp` in the same engine commit, `_cfull` ABI 3, `tests/fast` digest-equal).
   - 2026-10-17 (evening) → the golden regeneration commit `917d368` plus the regen-history merge `3af14c5`: the
     Battles TV fixes (`round.active` stays set outside Sandbox `d371e24`, farm upgrade rescale / re-spread
     `6a0ce1a`, sender queue check = the sender's mirror `42a2fc8`, chain lightning underground filter `613318d`,
     homing First = max distance travelled `022a1da`, regrow GetCopy `1036f4f`, pop-path status Remove `a9776b7`,
     regen history shortened in the pop tick `c3e3d2f`, MOAB sends with toggles `95a1d82`, visual status bits
     `a1d380d`, placement overlap rule `763c845`, MoveToPath child copy `36eb8c0`, sacrifice timing `33b72e9`), all
     mirrored in `fs_bloons.cpp` / `fs_round.cpp` / `fs_match.cpp` where native; `tests/fast` digest-equal,
     `tools/ci_local.py` 1600 passed.
   - 2026-10-17 (late) → main after the `fix-weapons2` merge: bank income weapon enters cooldown after its
     round-start shot (`8f63002`) and First/Last target scans walk the grid in rebuild order and stop a cell at the
     first non-beating node (`2c345fb`, `_ccore` ABI 5, `fs_towers.cpp` mirrored); goldens unchanged;
     `tools/ci_local.py` 1628 passed.
2. **C2 Per-tower native set** instead of the global `NATIVE_TOWERS` flag. Re-sync `fs_towers.cpp` once against
   the snapshot. Port in order of bot usage: meta loadout towers, Banana Farm and bank, Village, Bomb, the three
   Boosts Only powers. Training loadouts may not use unported towers (rather than porting Heli, the Bloonchipper
   store, Engineer sentries and Cobra first).
3. **C3 Native actions** (place, upgrade, sell, targeting, ability) with validation (map mask in `Data`), and native
   stop conditions (lives drop, round reached, tick budget). Today any non-send action forces a full export, a
   Python tick and a re-import (`fast/rollout.py:170-191`).
4. **C4 Runtime layout separate from export layout.** Typed projectile and status records, scratch buffers (no
   per-call allocations in `rows_in_range`, `find_target`, `do_multifire`, `process_bloons`; `Side::tower` lookup
   not O(n)), dicts synthesized only on export; no `PyObject*` in the live state, so `step` can release the GIL.
   Target: 100k ticks/s on busy fields.
5. **C5 Processes** with a forked, inherited data pack; the training entry point fails hard on a Python fallback
   (today a stale or missing build silently falls back with a warning, a 50x slowdown) and logs the reasons.
6. **C6 Differential tests on bot-generated action streams**; digest a 1 % sample of training matches against
   Python.
7. **C7 Pinned toolchain**: compiler version pinned and recorded; this machine is the reference platform
   (cross-platform bit identity of `std::atan2/sin/cos` in `fs_towers.cpp` is not a goal).

### Bridge (wave 1: native set, no silent fallback, engine diff)

**Per-tower native set (C2).** `bloonsim/fast/bridge.py` has `NATIVE_TOWER_TYPES: frozenset[str]` (empty until a
tower type's C++ port is digest-equal on the snapshot) instead of the global flag; `NATIVE_TOWERS` remains as a
read-only alias (True when any type may run natively). `BLOONSIM_NATIVE_TOWERS=all|none|Type1,Type2` overrides the
set per process (read at every check; `all` = every type). `check_supported(ms, gd)` decides per field: native only
if every placed tower (its type in the effective set — sub-objects by their root's type —, its state modelled, its
compiled spec accepted by `static.ensure_spec`), every live task (tower projectiles gated by the owner type and the
spec), status, spawn modifier, network message and pending action is supported. Helpers: `native_tower_types()`,
`tower_type_native(name)`, `tower_type_reason(name)`, `spec_reason(gd, name, seq)`, `config_reason(cfg, gd)`,
`due_action_reason(ms, gd)`.

**Fallback reasons.** `check_supported` returns a `bloonsim.fast.FallbackReason(kind, detail, tower_id=None)`: a
`str` whose value is the human detail (old string comparisons keep working), with `.kind`, `.detail`, `.tower_id`,
`.label` (`"kind: detail (tower N)"`); picklable. Kinds (`fast.REASON_KINDS`): `extension` (missing / stale build),
`disabled` (`Rollout(native=False)`, phase overrides, `core` not `cpp_full`), `tower_type` (outside the native set),
`tower_state` (sub-tower / aircraft, modifiers, bank / store, lifetime, flags, manual aim, weapon private), `spec`
(`SpecUnsupported`: unported task type, movement, status, weapon flag), `task`, `homing`, `status`, `bloons`,
`spawn_modifier`, `power`, `network`, `config` (UnknownsConfig, mode / ruleset, Sandbox, spectator), `stats`,
`round`, `action` (a due action other than SendBloons / a native Bloon power: Python until C3), `import`.

**Counting.** Every tick a C++-capable stepper runs on Python is counted: `Rollout.fallback_counts` and
`drive.fallback_counts(match)` (a `Counter` of reasons, keyed without the tower id), process-wide
`fast.FALLBACK_TICKS` (by kind); `fast.format_counts(counter)` prints them. `Rollout.fallback_reason` says why the live
state is on Python right now.

**No silent fallback (C5).**
- `Rollout(state, gd, require_native=True)` raises `fast.NativeRequired(reason)` (`.reason`, `.reasons`, `.tick`) the
  first time a tick would run on Python; the state is left exported at that tick. Default: `BLOONSIM_REQUIRE_NATIVE`
  (`1` = strict), else False.
- `Match` with `core="cpp_full"`: `drive.make_strict(match)` (or `match.require_native = True`, or the env switch)
  makes `step_full` raise the same way; `make_strict` also raises right away when the match would not reach the
  full-tick engine (extension, `core`, phase overrides, Sandbox / spectator). `Match.fork` does not copy the flag.
- `core.full_tick` raises `NativeRequired` under `BLOONSIM_REQUIRE_NATIVE=1` when `cpp_full` is asked for without
  the extension (otherwise it still quietly means Python).
- `fast.training_check(config, gd, upgrades=False)` (training entry points) raises `NativeRequired` listing every
  problem: the extension missing or stale (ABI), a config the C++ engine never runs, a loadout tower outside the
  native set, a native loadout type whose base spec does not compile (`upgrades=True`: at any legal upgrade order;
  `fast.native_problems` returns the list instead). What only shows up later (a tier whose spec does not compile, a
  non-native action) is caught per tick by strict steppers.
- `run_what_ifs(..., require_native=True)`: checks the extension before any worker starts; each job runs
  `training_check` on its state's config (once per config per process), switches it to `core="cpp_full"` and steps a
  strict Match; the first fallback raises `NativeRequired` in the caller. Custom runners get
  `WorkerContext.require_native`.

Until C3 lands every action other than SendBloons / a native Bloon power is a fallback tick (`action`), so a strict
run with placements / upgrades stops at the first one.

**Engine diff tool (`tools/diff_engines.py`, C6 groundwork).** Runs the same inputs on `core="py"` (a `Match`) and the
C++ engine (a `Rollout`, `BLOONSIM_NATIVE_TOWERS=all` unless `--native-towers`) and reports the first divergent tick
in the style of `bloonsim.trace.diff` (`real` = Python, `sim` = C++): `FIRST DIVERGENCE: state.tick T` (trace frame
tick T-1), slot, entity, field, values; "all differences in that frame" from the trace view (`sim_export` +
`view.canonical`); then "state fields that differ" from a bit-exact walk of both `MatchState`s (RNG streams, private
dicts, events, pending actions: what the digest covers but the trace view does not), labelled with tower / task /
bloon ids. Digests are compared every `--every` ticks (default 60); a mismatch restarts from the last equal checkpoint
(engine clones) and compares every tick, so the tick is exact. It also prints how many C++-side ticks ran on Python
and why.

```
python3 -I tools/venv_run.py <worktree> tools/diff_engines.py --list-zoos
  ... tools/diff_engines.py --zoo stage2a_park [--ticks 1200] [--every 30]
  ... tools/diff_engines.py --zoo tower:BombTower --tiers 2 --round 25 --map park
  ... tools/diff_engines.py --match meta:meta --map park --rounds 15 [--save-log run.json]
  ... tools/diff_engines.py --match meta:meta --map park --rounds 15 --sample-digests [--digests-out d.json]
  ... tools/diff_engines.py --replay run.json | --scenario pkg.mod:fn | --loadout0 A,B,C --max-ticks 6000
options: --scan  --ignore GLOB (view paths like projectiles, bloons.*.x; state paths like sides.*.tasks, events)
         --ignore-label 'LABELGLOB::PATHGLOB'  --tol X (trace view only; default exact)  --show N
         --native-towers all|none|A,B|env  --strict (a C++-side Python tick is an error, exit 3)
exit: 0 no divergence, 1 divergence, 2 usage / input error, 3 strict fallback
```

`--match S0:S1` records two ScriptedPlayers (decisions every 6 ticks) on the Python engine, checks that replaying the
action log on Python reproduces the recorded state (else exit 2: a replay problem, not an engine one), then replays the
log on both engines. `--sample-digests [N]` compares (and lists) the digests every N ticks (600 by default) for CI. The
zoos live in `tests/fast/zoos.py` (`idle`, `idle_boost`, `stage2a_park|rift|hydro|mine`, `meta`, `groupN`,
`tower:<Type>`; `--tiers` / `--round` / `--map` override). GameData is loaded once per process and the C++ static
tables once per GameData; `diff_engines(inputs, gd, ...)` is importable for repeated runs.

First runs (2026-10-17, this branch, C++ engine as on `semantics-v1`): `--zoo idle_boost` no divergence; `--zoo
stage2a_park` with native towers diverges at state.tick 53 on `sides[*].towers[*].flags['rot_game']` (the C++ tower
code predates the rotation fix) and, with that ignored, at state.tick 65 on Dart Monkey dart positions /
`weapons[0].aim_angle` (FirePosition launch point); `--match meta:meta --map park --rounds 15 --sample-digests`:
396 actions, 17,362 ticks, 29 digest samples equal, 25.6 s, but every C++-side tick ran on Python (`tower flags`
16,038, `tower modifiers / bank / store` 720, Bloonchipper spec `UseBloonStore` 603, the first `PlaceTower` 1): the
meta loadout has no native tower yet.

Tests: `tests/fast/test_native_gating.py` (native set and env override, per-tower `tower_type` / `spec` reasons,
strict Rollout / Match, action ticks, fallback counts, `training_check`, `run_what_ifs(require_native=True)`) and
`tests/fast/test_diff_engines.py` (a divergence planted in the Python INCOME phase reported at the exact tick and field
for `--every` 1 / 60 / 600, ignores, scan, strict, the action-log replay reproducing a scripted match, the CLI).
