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
                                    # [C7] checked against bloonsim/cpp/TOOLCHAIN.json (§12.2)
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

**Status on main (2026-10-17, before wave 1; see §9.1 for the re-synced tower port):** `bloonsim/fast/bridge.py` sets `NATIVE_TOWERS = False` (since the real-trace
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
   - 2026-10-20 → `450b757` (branch `sim-a0-cpp`, moved by the coordinator at merge): round-start timer list
     (ROADMAP A0, ES §2.4): `AddTimer` drops a timer with more time left than an existing one for its round, and
     `UpdateRoundStartTimer` erases a non-due timer for the round that starts in the next tick's pass. Trace-verified
     on the Training trace `btdb_20261017_163257` (`tests/trace_real/test_training_park_economy.py`); ported to
     `fs_round.cpp` (`add_timer`, `process_round_start_timers`, `start_round`) in the engine commit, `_cfull` ABI 17
     unchanged, `tests/fast` digest-equal; `UnknownsConfig.round_timer_list` default `"game"` (`"legacy"` selectable,
     Python fallback). Round-start ticks unchanged. Goldens unchanged (no golden commit): `state_digest` includes
     the timer list, and the lists do differ from the pre-A0 model in the golden matches (easy_vs_meta 88 ticks,
     meta_vs_idle 2, meta_vs_meta 123: dropped `host_complete` / `both_host_last` timers, one-tick stale fail-safes),
     but none of those ticks is a 600-tick golden sample; the stored digests pass as they are.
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
   Status: the pool, the GIL findings and the per-call overhead are in §10.10 (branch `cpp-proc`).
6. **C6 Differential tests on bot-generated action streams**; digest a 1 % sample of training matches against
   Python.
7. **C7 Pinned toolchain**: compiler version pinned and recorded; this machine is the reference platform
   (cross-platform bit identity of `std::atan2/sin/cos` in `fs_towers.cpp` is not a goal).
   - C6 / C7 status (branch `cpp-ci`): §12. Bot-stream engine diffs run in the CI gate with a fallback allowlist.
     The toolchain is pinned in `bloonsim/cpp/TOOLCHAIN.json` and stamped into `_cfull.BUILD_INFO`. The 1 % sampling
     of training matches waits for the training loop (C5).

### 9.1 Wave 1 status (2026-10-17, branch `cpp-core`)

**Layout.** `fs_towers.cpp` is split into one file per subsystem, all included by the unity build `fullsim.cpp`
after `fs_io / fs_bloons / fs_round / fs_match`; every cross-file function is declared in `fs_decl.h` (with the
shared constants, the float32 angle helpers `angle_from_dir / vector_from_angle / world_add_w`, `TCtx` and
`fire_direction`):

| file | owns |
|---|---|
| `fs_targeting.cpp` | grid build, eligibility, TargetingFilter, `find_target`, `scan_distance_grid`, `select_target` |
| `fs_tasks.cpp` | `run_task` (fire-time registry), Damage, MultiFire, AreaOfEffect, the live-kind registry (`process_live`), TASKS, CLEAN_TARGETS, round-end hook |
| `fs_projectiles.cpp` | FireAt (`spawn_projectile`), collision, the movement registry (`move`), terminate, round-end handling |
| `fs_weapons.cpp` | weapon state machine, Fire, launch positions, weapon sprite draw, round-start hook |
| `fs_towers.cpp` | stage-2 keys, TOWERS phase, firing sequences, reseed, Monkey Town |

Spec compilation (`bloonsim/fast/static.py`): `NODE_COMPILERS` maps a TaskSpec type to its compiler; anything else
raises `SpecUnsupported("task:<type>")` (documented targets in `WAVE2_TASK_TYPES`). The state keys the C++ code
models are `static.NATIVE_TOWER_FLAGS / NATIVE_WEAPON_PRIVATE / NATIVE_PROJECTILE_PRIVATE / NATIVE_MV_KEYS`, which
`bridge._tower_reason / _task_reason` check. `_cfull` ABI 4 (spec packs carry fire positions, TargetsIndependently,
MultiFire offset angles).

**Drift fixed against the semantics snapshot** (Python reference, ES section / commit tag):

- [verify1] `CBaseTower::GetLaunchPosition`: root tasks start at the tower sprite's FirePosition rotated by the game
  angle `flags["rot_game"]`, summed on the world float32 grid ([tv2-dart]); aim angle taken from the launch point.
- [verify1] `RotateToFaceTarget` also writes `rot_game` (`angle_from_dir`); [tv-super] a TargetsIndependently weapon
  never turns the tower.
- [tv-super] weapon sprite FirePosition (`DefaultSprite`): `weapon_sprite_draw` (`sprite_rot`, `aim_dir` in
  `WeaponState.private`), weapon launch position, TargetsIndependently search origin (tower + 0.1 x (launch - tower)).
- [tv2-dartling] manual-mode fire (ManualActive / ManualPassive): fire at the manual target, direction = aim - tower;
  manual towers are no longer refused.
- [verify1] the fire vector `extra["dir"]` (target - launch point) handed to the root tasks; [tv2-apprentice]
  [tv2-dartling] float32 spread applied to that vector (GetAngleFromVector2 + spread, GetVector2FromAngle);
  [verify1] Forward direction normalised in float32 and kept in `private["mv"]["fdir"]`.
- [verify1] MultiFire float32 angle chain (FireShots: wrapped atan2 of the passed direction + InitialOffset, deg +=
  AngleIncrement per child), [tv2-bucc] `_offset_vec` offsets on the world grid, MOAB mark skipped for a popped
  target.
- [tv2-dart][verify2] the world-position shadow `private["wpos"]` is state (it was kept only in C++ and not exported).
- [verify1] `prev = pos` also when the collision killed the projectile.
- [verify1] CLEAN_TARGETS (`NullifyTargetIfInvalid`) also drops a popped target and one at its path end.
- [tv2-engineer] reseed: a CreateTower sub-tower child takes no step.
- Checked unchanged: weapon state machine incl. `CanFireWithNoTargetsAndRoundInProgress` and the `round.active`
  gate [fix-farm], FiresOnRoundEnd cooldown after the round-start shot [fix-weapons2], disabled slots still
  FindTarget [tv2-engineer], MaxShots in Fire [tv-bucc], grid-order First / Last scans [fix-weapons2], underground
  rules, Close ties, hit rings / pierce on immune hits, AoE order (RBE then distance), damage path. Placement,
  upgrades (`on_tower_upgraded`, FirePlacementSequence), sells and sacrifices are actions applied on Python (C3), so
  their tick runs on Python and the next tick re-imports the result.

**Native coverage.** `bridge.NATIVE_TOWER_TYPES` = Dart Monkey, Tack Tower, Dartling Gun, Super Monkey, Monkey
Buccaneer. Every upgrade sequence of these whose spec compiles runs natively and stays digest-equal (slow test
`test_native_every_upgrade_sequence`, 1200 ticks per six sequences, digests every 20; zoos every tick for 3600 ticks
with Bloon Boost on park, the_rift, hydro_dam, mine, interchange; `tools/diff_engines.py --zoo stage2a_* --strict
--every 1`: no divergence, all ticks native):

| tower | native sequences | still refused (why) |
|---|---|---|
| DartMonkey | 70 / 91 | 21: `TowerModifier` (x/4 ability) |
| TackTower | 70 / 91 | 21: `MultiFire.ShotDelay` (4/x) |
| DartlingGun | 49 / 91 | 21 `RayIntersect` (4/x), 21 `EnableWeaponSlot` (x/4) |
| SuperMonkey | 49 / 91 | 42: `StatusEffect:MultiLayerDamage` (3/x, 4/x); [pkg1] these now compile (`TT_STATUS`), the 4/x ones still refuse `TowerModifier` |
| MonkeyBuccaneer | 14 / 91 | 50 `TowerModifier` (x/2+ aura), 21 `Harpoon` (ReturnToSender), 6 `LaunchAircraft`; [pkg4] the TowerModifier ones now compile (49 / 91) |

**Still falls back (wave 2).** Task types: StatusEffect with a Status, TowerModifier, Collectable, LaunchAircraft,
RandomFire, TimerFire, ChainTasks, DamageSpread, RayIntersect, Harpoon, RBEProjectile, CreateTower, Sacrifice,
EnableWeaponSlot, RestoreAmmo, Effect with sub-tasks, MultiFire ShotDelay, AreaOfEffect Duration. Movements: Target,
GoToTarget, MotionCurve, RotateAroundTower, ReturnToSender, MoveToTouch. Live kinds other than projectile (aoe,
timer, tower_modifier, collectable, chain, randomfire). Statuses: native since package 1 (9.2) except the firing
weapon statuses. Tower state:
modifiers / auras, bank, store, lifetimes, aircraft and sub-towers, ForwardFiring / UseBloonStore / MaxMoney weapons,
runtime `disabled_tasks` / `fire_modifiers` / `target_screen` weapon keys. All tower actions (C3).

**Extension points (TODO(wave 2) markers).** `fs_tasks.cpp run_task` (a case per TaskType) and `process_live` (a
case per TaskKind); `fs_projectiles.cpp move` (a case per MoveType); `static.NODE_COMPILERS` (+ a TaskType code in
`fs.h` and `static.py`); new files declare their functions in `fs_decl.h` and are added to `fullsim.cpp`; new state
keys go into the `static.NATIVE_*` sets the bridge checks.

**Sanity number** (`tools/bench_sim.py zoo`, Dart / Tack / Super 2 tiers, park round 28, 1800 ticks): Match py 763
ticks/s, Match cpp 2185, Rollout (C++) 47112, digests equal. No performance work in wave 1.

### 9.2 Package 5 status: collectables and bank (2026-10-18, branch `cpp-collect`)

**Native.** `bridge.NATIVE_TOWER_TYPES` adds **Banana Farm (all 91 upgrade sequences)** and the **Monkey Farmer**
(`static.PACKAGE5_TOWER_TYPES`). New file `bloonsim/cpp/full/fs_collectables.cpp` (+ `fs_collectables.h`, included
by `fs.h` inside `namespace fs`; declarations in `fs_decl.h`), ported from `engine/collectables.py`,
`engine/tasks/special.py` and `engine/tasks/core.py`:

- task types (`static.NODE_COMPILERS`, codes 50-53): **RandomFire** (seed = one tower MINSTD step, Lehmer-16807 wait
  and point draws, FireFullRange / modulo radius, MinimumRange, TargetIsWeaponTaskOrigin, the random offset as the
  children's fire direction), **Collectable** (two tower-RNG draws, MoneyRangeIncreasePerRound, CollectableIncomeMul,
  Bank deposits, AutoCollect, `_spawn_motion` / `_unit` float32), **IncomeChange** (bank income, BonusIncomeMul),
  **CollectCollectables** (the farmer: claim within Range, pull with Speed after CollectionDelay);
- live kinds (codes 50-52): `collectable` (expiry, Forward + KeepOnScreen clamping with the per-field bounds, speed
  decay), `hover_collect` (cursor and farmer pulls, `MoveTarget` arrival), `randomfire` (countdown, origin = the
  tower's position when the wait runs out); CLEAN_TARGETS clears a pending RandomFire's target, the round-end hook
  removes collectables whose params say RemoveOnRoundEnd;
- `TowerState.bank` (import / export: the tower tuple gets a 20th element; `_cfull` ABI 6 after the merge with package 1's ABI 5): deposits capped at
  MaxMoney, round-start interest `cvttss2si(f32(balance) * f32(InterestMultiplier))` then the cap, in
  `weapons_on_round_start` before the FiresOnRoundEnd shot;
- economy: `add_cash_source` (float64 cash, `cash_<source>` stat, CASH_CHANGED) with a `money_mult` hook (1.0; Eco
  Nerf / Eco Choke profile tasks are refused, package 8) and a `mod_value` hook (identity: `Mod.CollectableMoney`,
  `Mod.TargetRange`; towers with modifiers are refused, package 4).

Checked unchanged (wave 1 code): the farm round-start reset and spread cooldown (`reset_for_round`), the
FiresOnRoundEnd round-start shot + cooldown, MaxShots in Fire. `on_tower_upgraded` (shot rescale / re-spread) and
the mid-round placement reset run inside the UpgradeTower / PlaceTower actions, i.e. on Python until package 0b; the
state they leave is native.

**Still on Python.** The CollectAt / HoverCollect / WithdrawBank actions (the C++ entry points `col_collect_at`,
`col_hover_collect`, `bank_withdraw` are written, declared in `fs_decl.h`, not wired: package 0b), a pending
RandomFire of a sold tower (`user_tower`), RandomFire OnlyTargetPathLocations / OnlyTargetPlacementLocations (package
3), Collectables with LivesRange (`give_lives` not ported; native since `sim-lives-native`, §9.15), the Economy-power IncomeChange (MoneyPerRound /
CopyOpponentsEco, package 8). Bloonchipper still refuses on UseBloonStore (its CollectCollectables slot compiles).

**Tests** (`tests/fast/test_collect_native.py`): `Rollout(require_native=True)` digest-equal to Python on farm path 1
and path 2 tiers (incl. 4/2, 2/4 crosspaths), x/3 and x/4 banks with a preset balance (cap, interest, income), the
farmer next to farms; fast versions every 5-10 ticks, slow versions every tick over >= 3 round starts; slow sweep of
all 91 farm sequences (six per field, five maps); a mixed run with CollectAt / HoverCollect / WithdrawBank / a
mid-round upgrade / a sale on Python ticks, digest-equal every tick. `tools/diff_engines.py --match easy:easy --map
park --rounds 22 --every 1 --native-towers DartMonkey,TackTower,BananaFarm`: no divergence over 10874 ticks (9065
native; the rest are ticks with modifiers on a tower (Tower Boost, package 4) and the action ticks). The farm / farmer / bank trace tests
(`tests/verify/test_banana_farm_trace2.py`, `test_farm_upgrade_trace2.py`, `test_bank_income_round_start_trace.py`,
`test_monkey_farmer.py`) drive the WS3 fake tick driver or Sandbox traces (both Python-only by design), so they got no
`core="cpp_full"` switch.

### 9.3 Package 1 status: statuses (2026-10-18, branch `cpp-status`)

**Package 1 status.** Every status type runs natively in `fs_status.cpp` (rows A-10, A-16, A-19..A-22, A-31..A-51 of
`cpp_resync_a.md`, marked `[pkg1]`): the generic CStatusEffect (DoT / Napalm / RangeFromTower, the expiry rules, the
speed chain), Glue / StrongGlue / GlueOnTrack, Ice / Permafrost / AbsoluteZero(+Permafrost) with diminishing
returns, Stun, Daze, Slow / Sabotage / MOABSlow / CrippleMOAB, DamageMultiplier (in `apply_damage_f`, which
`fs_tasks.cpp apply_damage` now forwards to), ShredBloon, MoveOnCurve, MoveToPath / TempestTornado (speed-0 first
Process), VacStatus, BloonChipperSuck, HoldBloon, MultiLayerDamage / RBEDamage (no-children threshold, overflow
damage, RBE pool, cascading copies, RemoveOnPop), Foam / SignalFlare, the BloonSpeedBoost pair, and the IceShards /
ViralFrost bookkeeping with the ViralFrost interleaved move pass; plus ClearStatusEffects with the Remove pass,
DeleteBloon of the top bloon after RecursivePop, regrow copies with Apply, engine flags, GoneTower (one shared entry
per removed tower in `Bloons::gone`, exported as one Python object per entry), `apply_status` (CApplyStatusEffectTask,
compiled from the task params by `status_spec_from_py`) behind `run_task` `TT_STATUS`, and the CTowerRemovedEvent hook
(`status_make_gone_tower` / `status_on_tower_removed`, declared in `fs_decl.h`, for the tower layer's sell / remove).
The params are typed per kind (`fs_status.h`; generic task params shared and immutable) and rebuilt key by key on
export. `bridge._status_reason` replaces the status gate and refuses only: IceShards whose source tower is alive and
ViralFrost with depth > 0 (the weapon-clone fire and GetLastBloon are the task layer's; a removed tower's IceShards
only reports `weapon_status_without_tower`, exactly as Python), and a GoneTower shared by a status and a live task.
The spec compiler now compiles StatusEffect tasks (refused: the TargetAll / ApplyOnSpawn / ApplyForDuration power
branches and IceShards / ViralFrost tasks), so SuperMonkey x/4 (MultiLayerDamage in its manually fired slot) is native;
specs carry `placement_radius` (ABI 5). Tests: `tests/fast/test_status_native.py` (stripped Glue / Ice / Bomb /
Chipper / Apprentice / Ninja / Mortar / Sniper / Engineer / Cobra / Sub zoos, six injected families with live and
removed source towers, native `apply_status` against Python, import/export, refusals: digest-equal every tick for 600
ticks, `require_native`, `python_ticks == 0`); `tools/diff_engines.py --scenario
tests.fast.test_status_native:scenario_<family>_<live|gone>`.

### 9.4 Package 4 status: modifiers (2026-10-18, branch `cpp-mods`)

**Package 4 status.** The tower modifier stack runs natively in `bloonsim/cpp/full/fs_modifiers.cpp` (state structs in
`fs_modifiers.h`, included by `fs.h`; declarations in `fs_decl.h`), a statement-by-statement port of
`engine/modifiers.py`, `powers_sabotage.functionally_enabled` / `on_modifier_task_process` and
`powers_economy.live_round_duration` (rows marked `[pkg4]` in `cpp_resync_b.md`):

- `ModInst` (ModifierInstance, immutable, shared through `std::shared_ptr`) in `Tower::mods` (level / insertion-id
  order, stable sort), `ModSnap` fire-time snapshots in `TCtx::snap`, `Projectile::snap` and pending RandomFire tasks;
  values keep the Python types of the pairs (a non-pair value as `(v, v)`, lists for ActiveWeapon / EnabledSubtasks).
- `apply_stack` = `f32(f32(x*a) + b)` per pair with the int stats (PoppingPower, Damage, FireCount, CollectableMoney)
  truncated per step, flag pairs skipped; `apply_flag` = `(x and a) or b`; `functionally_enabled` = the
  `[override, value]` reading. Effective values: cooldown (AbilityCooldown for ManuallyFired) / FireDelay / range /
  CanTargetCamo every tick in `fs_weapons.cpp`; spotters (functional enable + effective range); MultiFire acquire range;
  on the snapshot: PoppingPower, ProjectileLifetime (of float(LimitedDuration)), ProjectileCutOff, ProjectileSpeed,
  Damage + CanPopAllBloons, FireCount (+ AngleIncrement rescale), AoE / RandomFire UseRangeModifier, the status
  CanPopAllBloons, the farmer's CollectCollectables range; `Mod.CollectableMoney` on the collecting tower.
- `TT_TOWER_MODIFIER` (code 40, `static._c_tower_modifier`; Area and RoundDuration refused): aura / timed / permanent
  tasks, the re-fired identical aura (id consumed, old task kept), ReplacesPriorityLevel / Stackable, ApplyToUserTower,
  TowerType filters, aircraft children, `seen` / ModifyNewlySpawnedTowers. Live kinds `tower_modifier` (source
  validity: removed / upgraded / retargeted, functional-enable transitions incl. the re-apply on re-enable, moving power
  tasks, `elapsed >= duration`, POWER_EXPIRED) and `tower_modifier_round_duration`. `recombine_if_dirty` +
  `combine_auras` (first changing aura per carried stat, d^2 through the source's own stack, disabled sources skipped)
  in `process_tower`, then the IsFunctionallyEnabled gate.
- Import / export: tower tuple + modifiers (after package 5's bank), projectile tuple + snapshot, RandomFire tuple +
  snapshot, modifier live tasks as `("tower_modifier" | "tower_modifier_round_duration", ...)`; `_cfull` ABI 7.

**Native.** `bridge.NATIVE_TOWER_TYPES` adds **Monkey Village** (`static.PACKAGE4_TOWER_TYPES`; 70 / 91 sequences,
4/x needs ChainTasks). The bridge no longer refuses tower modifiers, `has_aura`, projectile / RandomFire snapshots or
the two modifier task kinds. With packages 1 and 5 merged, the compiling sequences are: Dart 91 / 91 (x/4 Fan Club),
Village 70, Tack 70, Super 70 (4/x Temple needs Sacrifice), Bomb 70 (x/4 TimerFire; Bomb is not in the native set
yet, every compiling sequence is digest-equal), Buccaneer 49, Dartling 49. Tower Boost: the cast runs on Python
(ActivatePower, package 8), the live boost task (all towers existing at cast, running cooldowns shortened at once,
expiry after 721 ticks with POWER_EXPIRED) runs natively; likewise the victim side of sabotage TowerModifiers (Knock
Out, Team Tower Stun, Slow ...).

**Verification.** `tools/diff_engines.py --strict --every 1` (all ticks native, no divergence): zoos `village` 600,
`village_mix` 1200, `village_cta` 1200, `tower_boost` 1200, `village_boost` 1200, `bucc_aura` 1200, `dart_fanclub` 1200,
`ability_fire` 1500 (abilities begun in the start state: the TowerModifiers fire natively), `village_farm` 2400,
`tower:MonkeyVillage --tiers 3/4`. Every compiling sequence of Village / Dart / Tack / Super / Bomb / Buccaneer /
Dartling, six per field with Villages or fillers in aura range, abilities begun in every other chunk, 1200 ticks,
digests every 5, `require_native`: no divergence. `tests/fast/test_modifiers_native.py`: the zoos (600 ticks every 10;
slow: 3600 ticks every tick), Tower Boost expiry, sabotage arrivals (Knock Out on an aura source), Fertile Soil
RoundDuration, Villages over farms (RandomFire snapshots), import / export round trip, compile verdicts, Village in the
default set. `tests/verify/test_village_trace2.py` is a Sandbox trace (Sandbox stays on Python by design): no
`core="cpp_full"` switch.

**Still on Python.** Per-fire `fire_modifiers` (Temple), TowerModifier Area / RoundDuration firing (power tasks are
fired by Python anyway), OverclockTask (package 7), the sabotage profile tasks (Price Gouge's UITowerCostMult, ...),
moving power modifiers over aircraft (aircraft are package 6), price modifiers in the (Python) purchase actions.

### 9.5 Package 0b status: native tower actions and stop conditions (2026-10-18, branch `cpp-actions`)

**Package 0b status.** C3 is done for every native tower type: `bloonsim/cpp/full/fs_actions.cpp` (+ `fs_actions.h`,
included by `fs.h`) applies PlaceTower, UpgradeTower, SellTower, SetTargeting, SetAimPoint, UseAbility (the button's
BeginFiring) and TowerCommand (the non-aircraft rejection) in APPLY_ACTIONS exactly as `match.match._do_*`: the same
validation order, prices (`tower_price`, `sell_value`), placement legality (`data.mask.mask_allows` on the mask added
by `static.ensure_map` -> `Data.add_mask`, `footprints_overlap` on world float32 positions), `create_tower` (id, the
`side{i}.clock_seed` MINSTD seed, default manual target, weapons, `has_aura` / `can_rotate`, placement sequence),
`draw_sort_towers`, `apply_upgrade` (weapon sync, `weapon_detached`, targeting rules, the upgrade-set target mode
sequence, RNG step), the sold flag with removal after the tower's Process (`fs_towers.cpp`; `remove_tower` kills
TerminateOnTowerRemoved projectiles, gives the others the `gone_tower` GoneTower object and calls package 1's
`status_make_gone_tower` / `status_on_tower_removed`), and every Event / ActionResult (incl. ACTION_REJECTED and the
`TowerCommand:<cmd>` unimplemented report) in Python's order and types. After the package 5 merge also CollectAt,
HoverCollect and WithdrawBank (through `col_collect_at` / `col_hover_collect` / `bank_withdraw`), the lobby Monkey
Farmer (`farmer_refusal`, free), Banana Farm placement while the round is active (`reset_for_round`, B-04) and
upgrades during a round (`on_tower_upgraded`: `rescale_shots`, re-spread cooldown, B-30). After the package 4 merge
the prices carry the Cost pairs (placement: `combine_auras` at the point for the type, then Price Gouge's moving power
pairs `placing_cost_pairs`; upgrade: the tower's own stack incl. the combined aura entry), a placed tower picks up
moving power modifiers (`on_tower_placed`), aura towers (Monkey Village) are created natively (`has_aura`; the stack is
recombined by `process_tower`) and an upgrade marks the stack dirty. Per-spec lifecycle data comes from
`compile_spec()["life"]`; an upgrade's spec is compiled on demand through `Data.set_spec_compiler` (the Python
`ensure_spec`). `bridge.pending_pack` carries the arguments (kinds 3..11, a 10th "extra" tuple), the state pack carries
the config loadouts; `_cfull` ABI 6.

What still runs the action's tick on Python (`tower_actions_precheck` -> `Sim.step` code 2, reason from
`bridge.due_action_reason`): a placement of a type outside the native set or whose base spec does not compile; a
lifecycle the C++ engine does not create (`life["reason"]`: Duration, AircraftList, CanBeOverlapped types, an
upgrade-set target mode on a tower with TowerModifier tasks); an upgrade to such a spec or one that does not compile
(Super 4/x Temple, Village 4/x, ...); an upgrade naming an unknown id after a
placement in the same tick; a sale under RoundSellPriceModifier, whose GoneTower a status / status-applying projectile
reads (a sale of a tower with pending RandomFire tasks is native since package 3: `ColTask::user_tower`, §9.8); an
upgrade of a tower with `removed_slots` (package 3; **native since C8-1**, branch `sim-c8-sales`: `apply_upgrade`
keeps the listed slots None as `towers._sync_weapons` does, zoo `temple_crosspath`); non-int / non-str arguments.
**Refused on purpose (C8-3):** a sale under a non-zero RoundSellPriceModifier: `engine/towers.py:sell_value` raises
`NotImplementedError` for it, so `tower_actions_precheck` sends the tick to Python to let the reference raise. The game
data has `rules.round_sell_price_modifier = 0.0` (`sell_price_modifier` 0.8), so the branch is dead under the data the
bot plays; `tests/fast/test_actions_native.py::test_round_sell_price_modifier_is_zero_in_the_data` fails if a data
update changes it. (The GoneTower part of this sentence is native since package 6+, §9.13.) SetCursor, the Sandbox / spectator
actions, Overclock (tap / pick, package 7) and flight commands (package 6) stay on Python. [pkg6] SetCursor, the
flight commands and the placement, upgrade and sale of Ace / Heli are native since package 6 (9.6).

**Stop conditions.** `Sim.step(n, skip_first=False, stop=(lives_below_0, lives_below_1, round_reached, queue_empty))`
returns code 3 when one holds before a tick (the first included); `Rollout.step(n, stop=StopWhen(...))` exposes it and
`Rollout.stopped` names the condition ("lives0", "lives1", "round", "queue"); the Python fallback ticks test the same
conditions (`StopWhen.hit`). `queue_empty=S`: field S has an empty send queue and no sent wave in flight toward it.

**Verification.** `tools/diff_engines.py --match tests/fast/data/native_easy.json:tests/fast/data/native_easy.json
--map mine --rounds 30 --strict --every 1` (Dart / Tack / Super scripted players, 470 actions incl. 44 upgrades and
Bloon Boost): 32,365 ticks all native, no divergence; park 7,600 ticks every tick: no divergence. Tests:
`tests/fast/test_actions_native.py` (the recorded scripted match replayed on a strict Rollout, 12,000 ticks, digests
every 60, zero Python ticks; every rejection reason; the one-tick fallback of an unsupported upgrade; UseAbility on
SuperMonkey x/4; Banana Farm / Monkey Farmer / CollectAt / HoverCollect / WithdrawBank every tick for 5,000 ticks; a
Village's Cost aura on native placements / upgrades and Dart 0/4 Fan Club through UseAbility; stop conditions native
and on Python); `test_full_tick.py::test_native_tower_actions_identical` now
requires zero Python ticks.

**Python reference notes.** `towers.draw_sort_towers`'s comparator is not a strict weak order when two different
CanBeOverlapped types are compared (`less(a, b)` and `less(b, a)` are both true), so the order then depends on the
sort algorithm (timsort here, libc++ insertion sort in the game); fs_actions.cpp refuses such types instead of guessing.
`data.mask._sqrtf` takes `v ** 0.5` (C `pow`), mirrored as `std::pow(v, 0.5)`. The land mask test allows PATH pixels
(a Dart Monkey can be placed on parts of park's track in both engines); not checked against the game here.

### 9.6 Package 6 status: aircraft (2026-10-18, branch `cpp-air`)

**Package 6 status.** The list aircraft of placed towers fly natively: `bloonsim/cpp/full/fs_aircraft.cpp` (+
`fs_aircraft.h`, included by `fs.h`; cross-file declarations in `fs_decl.h`), a statement-by-statement port of
`engine/aircraft.py`, `engine/subtowers.py` `_process_flying` / `process_aircraft` and `match.match.apply_cursor`
(rows B-06, B-22, B-25, B-40, B-42, B-68, B-160, B-162..B-165, B-170 marked `[pkg6]` in `cpp_resync_b.md`):

- the AIRCRAFT phase (`step_tick` after ROUND_SPAWNING): `rotates_to_target` every tick, `recombine_if_dirty`, the
  weapons in `runnable_slots` order (FiringSequence included: Ace 4/0 Spectre), `elapsed`, then `UpdateMotion`;
- flight: FollowPath on the unit paths (figure-8s / circle built with the f32 `_loop` formula, `CPath::Move`), off path
  after a `flight_path` switch (`nearest_by_heading`, the 0.0533 rad turn, join test, `nearest_distance`),
  FollowPlayer / LockInPlace towards the movement target, Patrol (d^2 < 400), Pursuit (target = the strength-grid scan
  `scan_strength_grid` through the camo / underground filter, stand-off vector, `Mod.AircraftSpeed`, the re-pick in the
  tick a target dies with a zero step), avoidance between the field's aircraft, the generic move with map clamping,
  `UpdateRotationToTarget` (4.25 rad/s, no turn under d^2 7000), all sums on the world grid (`f32.world_add` incl. its
  half-origin guard), libm on doubles rounded as the reference;
- weapons (`fs_weapons.cpp`): ForwardFiring (aim and `extra["dir"]` from `rotation_deg`, no manual mode, no re-aim
  from the launch point), the aircraft branch of RotateToFaceTarget (`set_rotation`), launch positions from
  `rotation_deg`; aircraft weapon references `("aircraft", parent, seq, slot)`;
- actions (one-line hooks in `fs_actions.cpp`): PlaceTower of an AircraftList tower creates its plane
  (`air_spawn_list_aircraft`: id, RNG copy, flags in Python's order, the plane's placement sequence,
  `init_list_aircraft` at 90 degrees), TowerCommand `flight_mode` / `move_target` / `patrol` / `flight_path` with the
  Python rejections (`air_tower_command`), **SetCursor** (new pending kind 13, `air_set_cursor`; `apply_cursor`
  runs every tick after APPLY_ACTIONS), UpgradeTower of a tower with aircraft (`air_on_parent_upgraded`: the child
  loop of `apply_upgrade`, RNG copy, the parent's sequence, the new aircraft spec, `_sync_weapons` with its
  `swapped_slots_last`, detached darts) and the sale (`air_remove_children` in `remove_tower`: children first, then
  the parent unlink);
- specs: `static.compile_aircraft_spec` / `ensure_aircraft_spec` (key `aircraft|parent|seq`: the parent's resolved
  `.aircraft` with the aircraft type's raw fields as fallback, flight fields `AirSpec`), `static._attach_aircraft`
  (the parent spec's `aircraft_spec`, TowerLife reason AircraftList dropped), ForwardFiring weapons compile;
- import / export: the tower tuple's 22nd element is the AirState field tuple (the flags entry holds a `None`
  placeholder at Python's key position; `bridge._air_unpack` rebuilds the dataclass), the player tuple carries the
  cursor; `bridge._aircraft_reason` checks the state shapes; `_cfull` ABI 9.

**Native.** `bridge.NATIVE_TOWER_TYPES` adds **Monkey Ace** and **Heli Pilot** (`static.PACKAGE6_TOWER_TYPES`): every
compiling sequence, Ace 4 / 91 (0/0, 1/0, 2/0, 4/0) and Heli 49 / 91 (every combo up to 3/x and x/3), digest-equal.

**Still on Python / refused.** Ace 3/x (Target movement, package 2) and x/1+ (TimerFire, package 3); Heli 4/x (Target
movement) and x/4 (RedeployTower / ChangeSubtaskEnabled tasks, LivesRange collectables, the RedeployTower flight mode);
LaunchAircraft and launched aircraft (Phoenix, Supply Drop, Aircraft Carrier: curve flight, custom paths, Duration /
TerminateAtEndOfPath removal); the sale of a tower whose aircraft's GoneTower a status or a status-applying aircraft
projectile would read (Heli x/3 Downdraft, Ace 4/0 Spectre bombs: `air_action_native`, the same rule as for towers in
fs_actions.cpp) and an upgrade to a tier that does not compile run their tick on Python; the next tick is native.

**Verification.** `tools/diff_engines.py --strict --every 1`, all ticks native, no divergence: zoos `ace` 600, `heli`
1200, `air_village` 1200 (mine), `ace_paths` 3600 (off path + rejoin), `heli_cursor` 3600, `heli_pursuit` 3600,
`heli_lock` 3600, `heli_patrol` 3600 (park), and `heli_pursuit` / `heli_cursor` on mine, `ace_paths` / `heli_patrol`
on interchange, 2400 each. `tests/fast/test_aircraft_native.py`: the eight zoos (600 ticks every 10; slow: 3600 every
tick, other maps 2400), that the zoos really fly every mode, the import / export round trip, native placement and
flight commands (rejections included) with zero Python ticks, native SetCursor, native upgrades / sales of Ace and
Heli (and the one-tick fallback of Heli 4/0), compile verdicts, the default set; slow: the sweep of every compiling Ace
/ Heli sequence (six per field, five maps, flight preludes, 1200 ticks, digests every 5) and a seeded random stream of
placements, upgrades, flight commands, cursors, sales and sends over 3000 ticks, digest-equal every tick. The real-trace aircraft tests (`verify/test_heli_flight_trace3.py`,
`test_heli_trace2.py`, `test_ace_trace2.py`) are Sandbox replays, Python-only by design: no `core="cpp_full"` switch.

**Python reference notes.** `aircraft._live_row` follows a `("first_child", side)` scratch map that nothing writes, so
a pursued / curve target is simply dropped when popped (the next pick happens in the same tick with a zero step).
`subtowers._process_flying` calls `process_weapon` without `global_range` (B-165 says 1000 for global modes; no list
aircraft weapon has one). A `flight_path` switch before the plane's first motion leaves it frozen off path (`vel` is
still (0, 0), so the off-path step and turn are zero); the zoo `ace_paths` therefore switches after 90 ticks. Off-path
flight is not clamped to the map (planes fly to y < 0 while turning). Not checked against the game here.

### 9.7 Package 2 status: projectile movements and the bloon store (2026-10-18, branch `cpp-move`)

**Package 2 status.** Every movement of `engine.projectiles` but MoveToTouch runs natively in
`bloonsim/cpp/full/fs_projectiles.cpp` (rows B-36, B-38, B-46, B-85, B-89, B-92, B-93, B-95..B-101, B-103 of
`cpp_resync_b.md`):

| movement / feature | C++ | Python reference |
|---|---|---|
| Target (homing) | `spawn_projectile` MV_TARGET (normalised f32 dir, spotter cut-off with `draw_target_range`), `seek` (First = max distance travelled from -1.0, Last, Close, Strong; ties = last), `move_target` (f32 turn chain, world-grid step), `target_on_collision` | `_move_target`, `_seek`, `_angle_off`, `_target_on_collision` |
| bloon events | `homing_event` called from `fs_bloons.cpp` (escape after `lose_lives`; pop without children before the status seam; pop with children with the first child; regrow at the end of `do_regrow`); `SideState.homing` is the 14th element of the side tuple | `homing_event`, `homing_set`, `bloons._leak / _pop / _no_child_event / _regrow` |
| GoToTarget | `move_goto` (float32 scalars on the world grid, point = world origin when unarmed), `goto_retarget` (strict `<`) | `_move_goto`, `_goto_retarget` |
| MotionCurve | `init_curve` (polar rotation, `hypot` scale, one tower-RNG draw), `move_curve` (300-sample cache, `bez_len`); the rotated curves / lengths are shared `CurveSet`s with their Python tuples kept for export | `_init_curve`, `_move_curve`, `_bez_pt`, `_bez_len`, `_rot_pt` |
| RotateAroundTower | spawn on the orbit (prev = launch point), `move_rotate` | `_move_rotate`, `_orbit_pos` |
| ReturnToSender / Harpoon | `rts_fire` (lock, StartOnTarget collision inside FireAt), `move_rts` (PullTarget on the world grid), `cutoff_now` (CHarpoon::OnCutOffEnd fires every sub-task at the carried bloon), the Harpoon OnCollision branch, terminate tasks on the carried bloon | `_rts_fire`, `_move_rts`, `_cutoff_now`, `on_collision`, `terminate` |
| RBEProjectile | `rbe_on_collision` (route-length fraction, own filter, uint RBE, InformDamageFromParentTask amount via `TCtx.has_inform`), RBE terminate | `_rbe_on_collision`, `true_rbe`, `tasks.core.damage` |
| bloon store | `store_can_fire` (dead ids leave, MOAB-class blocks, Ceramic 3), `UseBloonStore` gate / push in `fs_weapons.cpp`, `can_rotate` every tick | `weapons.store_can_fire`, `_process_weapon` |

State: `fs_move.h` holds the static `MoveSpec` (compiled by `static._move_spec`, node key `mvs`) and the per-projectile
`MvState`; `private["mv"]` is rebuilt from `MvState` only on export (`proj_priv_to_py`, Python's key order per
movement) and parsed back on import (`mv_import`), so the hot path never touches the dict. `rbe_cur` is written back
to `private` when it changes. `_cfull` ABI 9 (side tuple + homing, node keys `mvs` / `harpoon` / `rbe`, Damage
`inform_from_parent`, weapon `use_store` / `store_cap`). The bridge no longer refuses `side.homing`, the movement types
of `static.NATIVE_MV_TYPES` with the keys of `NATIVE_MV_KEYS`, RBE projectiles or `bloon_store`.

**Native coverage.** `bridge.NATIVE_TOWER_TYPES` + `static.PACKAGE2_TOWER_TYPES`: Boomerang Thrower 70 / 91 (4/x:
RestoreAmmo), Bloonchipper 70 / 91 (x/4: TimerFire), Monkey Sub 34 / 91 (RemoveStatusEffect 3/x, DamageSpread x/4),
Monkey Apprentice 14 / 91 (ChainTasks 2/x+, LaunchAircraft x/4). Buccaneer x/4 (MOAB Takedown Harpoon) now compiles:
70 / 91 Buccaneer sequences (4/x LaunchAircraft). With package 6 merged, the aircraft Target projectiles compile:
Monkey Ace 5 / 91 (3/0 Neva-Miss added; the rest TimerFire) and Heli Pilot 70 / 91 (4/x Apache added; x/4
RedeployTower), digest-equal in `test_aircraft_native.py::test_native_every_upgrade_sequence` and the `air_target`
zoo. Still refused by other packages: Ninja (CreateTower, BloonSpawnedEvent), Spike Factory (RandomFire
OnlyTargetPathLocations), Engineer (Effect with sub-tasks), Bomb x/4 (TimerFire). MoveToTouch stays refused (no 6.24 data); RBEProjectile with a Collectable child
(Engineer 4/x, `rbe_money`) is refused ([C8-4] native since `sim-c8-towers`, §9.14).

**Tests.** `tools/diff_engines.py --strict --every 1 --native-towers all`, no divergence and every tick native:
`tower:BoomerangThrower` tiers 2 / 4 park, 4 mine (3600), 3 interchange; `tower:MonkeySub` 2 park, 3 mine, 3
interchange; `tower:Bloonchipper` 2 / 4 park, 4 mine, 4 interchange; `tower:MonkeyApprentice` 2 park;
`bucc_harpoon`. `tests/fast/test_move_native.py`: fast zoos (600 ticks, digests every 10) with a census that the
movement really occurs; slow 3600-tick zoos every tick (`boomer_glaive`, `sub_chipper`, the tower zoos on mine /
interchange); Harpoon on MOABs through native UseAbility; the Sub spotter cut-off (travelled = -1); import / export
of live Target / GoToTarget / MotionCurve / ReturnToSender projectiles, homing observers and stores mid-flight;
RotateAroundTower and RBEProjectile on patched specs (a `GameData` copy whose resolved Boomerang 4/0 drops
RestoreAmmo / TotalAmmo, whose Dart dart becomes an RBEProjectile); the per-sequence sweep of the four towers (slow);
the Boomerang trace windows of `verify/test_boomerang_trace2.py` with the Boomerang native (that file now re-fetches
the tower / projectile objects after each tick, as a native tick exports new ones).

**Python reference notes.** `_move_rotate` keeps the last centre when the tower is gone (B-100 said OnCutOffEnd +
terminate; Python wins, ported as is). `_angle_off` takes the double `sin/cos` of the sim heading, not the stored
float32 `dir` the game's GetAngleBetweenVectors reads (ported as is). `_cutoff_now` for a Harpoon reads
`mv.get("carried", p.target_bloon)`, so a ReturnToSender harpoon without a carried bloon never falls back to its
target. `side.homing` keeps the ids of dead projectiles until the bloon's next event (digested; ported as is).
`math.hypot` (MotionCurve scale / travelled, ReturnToSender travelled) is mirrored with `std::hypot` then f32; a 1-ulp
libm difference would only show at a float32 rounding boundary (none seen).

### 9.8 Package 7 status: sub-towers, lifetimes and abilities (2026-10-18, branch `cpp-subtowers`)

**Package 7 status.** `bloonsim/cpp/full/fs_subtowers.cpp` / `fs_subtowers.h` (rows B-07, B-11, B-13, B-17, B-18,
B-21, B-23, B-24, B-37, B-125, B-130, B-131 of `cpp_resync_b.md`, marked `[pkg7]`):

| feature | C++ | Python reference |
|---|---|---|
| tower lifetimes | `sub_tick_lifetime` (first in `process_tower`; real-time `lifetime_left` always, `round_lifetime_left` while the round runs, `<= 0` removes and skips the Process); `Tower::sub` (`SubSt`), tower tuple [22] | `towers.tick_lifetime`, `_lifetime_runs` |
| pending join | `sub_pending` (the TOWERS loop skips `pending_add`), `sub_join_pending` (flag dropped, `draw_sort_towers`) | `towers.process_towers` |
| CreateTower | `create_subtower` (TT_CREATE_TOWER): `create_tower(kind="subtower")` from the base `(type, ())` spec, then RNG 1, `pending_add`, the parent-level spec, `round_lifetime_left`; specs compiled with the node (`static._node_pkg7`, every legal combo of the parent types) and found by `spec_for` | `subtowers.create_subtower`, `_create`, `towers.create_tower` |
| placement search | `sub_place_search` (OnlyTargetPlacementLocations: 30 re-draws, `can_place`), hooked in `fs_collectables.cpp random_fire_sub_tasks` | `core._random_fire_sub_tasks`, `_placement_ok`, `placement.can_place` |
| removal | children through `air_remove_children` (generic recursion + parent unlink), `sub_on_remove` (BoostReducer flag); the sale precheck admits sub-tower children | `towers.remove_tower` |
| Overclock | `overclock_task` (TT_OVERCLOCK), `sub_use_ability` in `do_ability` (tap / pick with `fire(count_shot=False)` / direct target, `overclock_target_ok`), `sub_tap_to_idle` in the COOLDOWN branch, the `ability_target` pop after a ManuallyFired Fire | `special.overclock_task`, `abilities.use_ability`, `weapons._process_weapon` |

`_cfull` ABI 11 (tower tuple + lifetimes, node key `sub`). Bridge: sub-towers are checked as towers gated by their
parent's type (`_tower_reason` sub branch, `static.NATIVE_SUBTOWER_FLAGS` = tower flags + `pending_add`), float
lifetimes are accepted, `flags["ability_target"]` (int) and `private["target_screen"]` ("tap" / "open") are native
state, a live RandomFire with `place_only` is imported.

**Native coverage.** `static.PACKAGE7_TOWER_TYPES = {"NinjaMonkey"}`: 70 / 91 Ninja sequences compile and are
digest-equal (x/4 waits for BloonSpawnedEvent, package 3). The Shadow Double slot is inactive at every tier, so real
play never builds a shadow; the zoo prelude `begin_shadow` winds it up (a committed wind-up fires whatever the slot
enable), which runs the placement search and CreateTower natively on real data. Engineer: every real sequence needs
Effect with sub-tasks (and 4/x TrapBloon), package 3; it joins the native set (with `MonkeyEngineerSentry` /
`MonkeyEngineerSentryTier4`) when `cpp-tasks` is merged and re-swept. Until then its sentries and Overclock are tested
on a patched `GameData` (SpawnTurret's RandomFire fires the CreateTower directly after a WaitTimeRange, so the
sentry is created in the TASKS phase and is pending in that tick's TOWERS loop): 55 / 91 sequences digest-equal.

**Tests.** `tools/diff_engines.py --strict --every 1 --native-towers all`: zoos `ninja` (1200 ticks) and `ninja_mix`
(3600), no divergence, every tick native. `tests/fast/test_subtowers_native.py`: Ninja zoos (fast, and every tick for
3600 ticks on four maps, slow), Shadow Doubles re-armed across round ends / starts with a fresh import every 250 ticks
(the reseed of live sub-towers, slow), import / export of sub-towers, compile verdicts, the patched Engineer
(sentries, Overclock tap / pick / direct / rejections, Overclock on a sentry and between rounds), a seeded random
action stream (placements, upgrades, Overclock uses, sales, sends; 3000 ticks every tick, slow), the per-sequence sweep
of Ninja and the patched Engineer (slow), and every ManuallyFired ability of the native towers through the native
UseAbility action at several ticks (slow).

**Python reference notes.** `subtowers.create_subtower` adds `extra["dir"]` to the target point whatever set it: from
a RandomFire without TargetIsWeaponTaskOrigin (the Shadow Double) the dir is the random offset itself, so the shadow
lands at origin + 2 x offset (the game's CCreateTowerTask::FireAt adds the direction to its FireAt *position*, which is
the RandomFire origin); ported as is. `create_subtower` syncs the weapons with the base `(type, ())` spec and only then
sets the parent-level `upgrade_seq` (the sentry runs the upgraded spec with base-spec weapon states); ported as is.
`subtowers._create` appends the sub-tower to `parent.children` although its comment says the sentry is not in the
+0x128 list (removal recurses into it; the reseed and the upgrade loop skip it by kind); ported as is.

### 9.9 Package 3 status: the remaining task types (2026-10-18, branch `cpp-tasks`)

**Package 3 status.** `bloonsim/cpp/full/fs_tasks.cpp` (+ `fs_tasks.h`, included by `fs.h`: the TaskType codes 30..39
and 45 (BloonSpawnedEvent; 40 is package 4's TT_TOWER_MODIFIER), the live kinds 30..36, `NodeExt3` (node fields, the
`x3` dict of `static._x3`) and `LiveTask`) ports, statement by statement from `engine/tasks/core.py` / `special.py`:

| task type | C++ | live kind |
|---|---|---|
| MultiFire ShotDelay | `do_multifire` -> `make_timer` (shots 1.. at `f32(ShotDelay * i)`, the burst's own target / point / hit row, no "dir") | `timer` (`live_timer`) |
| TimerFire | `do_timerfire` (FireAt = Process(0)) | `timerfire` (`timerfire_step`) |
| AreaOfEffect Duration | `do_aoe` -> `aoe_apply`, refires every tick until `elapsed >= duration` | `aoe` (`live_aoe`) |
| Effect with sub-tasks | `do_effect` (UseDirection, the animation end compiled from `EFFECT_STAGE_LENGTH`) | `effect` (`live_effect`) |
| ChainTasks | `do_chain` / `chain_path` / `chain_noise` (2 x 2 tower-RNG steps when \|end - start\|^2 >= 200, none for a removed tower) / `chain_attack` (the firing weapon's filter + CanTargetUnderground, the last unlit / unrung candidate) | `chain` (`live_chain`) |
| RayIntersect | `do_ray` (model binary_geometry: `ray_radius` from the scaled sprite bounds, float32 segment test, `weapon_range` over the stack) | - |
| EnableWeaponSlot / RestoreAmmo | `do_enable_slot` / `do_restore_ammo` (SlotIndex, first enabled slot, RoundRobin) | - |
| DamageSpread | `do_damage_spread` (raw u32 pool, StrengthThenDistance, popped parents through package 1's `apply_status` with the `{Kill, flag_0x74}` MultiLayerDamage spec) | - |
| RemoveStatusEffect | `do_remove_status` -> fs_status `remove_status_named` (Camo / Regen columns, then the status entry); a Status without a STATUS_FLAGS bit is refused (the reference only reports it) | - |
| TrapBloon | `do_trap` (IncPopCount on parent + tower, BF_LOCKED, `f32(RBE * 2000)` Plasma, can pop all) | - |
| Sacrifice | `do_sacrifice` (slots disabled, strict `r^2` range test, categories, unsellable / sold / sacrificed flags, TOWER_SOLD value 0) | `sacrifice` (`live_sacrifice` -> `sacrifice_enable_weapons`: bonus slots, slot 7's per-fire Damage modifier via `with_fire_modifiers` in CWeapon::Fire, removed slots) |
| BloonSpawnedEvent | `do_spawn_event` (f32 Duration, count -1, origin (0, 0)); `on_bloon_spawned` (called last by `fs_bloons.cpp add_bloon`, like `bloons.spawn`: the live tasks then the pending ones, count -= 1, alive / not popped / TargetingFilter, every child at the bloon with path + i; a StatusEffect child with AllowTimeRemainingOverride through `spawn_event_status`: a spec copy whose Duration (and params "Duration") is the time remaining); not ended by a sale (the owner-less context applies statuses without a source tower, as the reference) | `bloon_spawned_event` (`live_spawn_event`) |
| RandomFire | ONE implementation: package 5's `fs_collectables.cpp` (`random_fire`, `random_fire_sub_tasks`, `process_random_fire`) with OnlyTargetPathLocations (`rf_path_search`: `find_nearest_path` on the side-local route points, `flags["prev_target_pos"]`, the `side<i>.libc_rand` jitter), else package 7's OnlyTargetPlacementLocations (`sub_place_search`), and the sold owner (`ColTask::user_tower`) | `randomfire` (package 5) |

Live tasks are tagged tuples (`fs_io.cpp live_from / live_to`, `bridge._live_pack / _live_unpack`; the modifier
snapshot last); `bridge._live_shape` checks every field's Python type so the export rebuilds identical dataclasses
(chain node timers are numpy float32, chain `lines` keys 0..n-1). CLEAN_TARGETS clears `target_bloon` on TimerState
as on projectiles and RandomFireState; round end removes the kinds with `remove_on_round_end` (AoeState). `_cfull`
ABI 12 (on top of package 7's 11: the package-3 live tuples incl. `bloon_spawned_event`, node key `x3`, route local
points, randomfire `path_only` + `user_tower`).

**Native towers.** `static.PACKAGE3_TOWER_TYPES` = Mortar Tower, Spike Factory, Glue Gunner (91 / 91 sequences each,
abilities every 400 ticks, `test_package3_every_upgrade_sequence`). With this package these towers already in the
native set compile at every sequence and were re-swept digest-equal (91 / 91 each unless noted): Dartling (Ray of
Doom, Rocket Storm), Tack (Blade Maelstrom), Village (Energy Beacon), Super Monkey (Temple), Bomb (x/4 TimerFire),
Boomerang (4/x RestoreAmmo), Bloonchipper (x/4 TimerFire), Monkey Sub (RemoveStatusEffect, First Strike), Monkey Ace
(x/1+ TimerFire, `test_aircraft_native` sweep), Ninja (x/4 Sabotage Supply Lines: BloonSpawnedEvent; also the
`test_subtowers_native` sweep). `static.PACKAGE7_TOWER_TYPES` += Monkey Engineer, MonkeyEngineerSentry,
MonkeyEngineerSentryTier4 (real data: 70 / 91 sequences compile, every one digest-equal; Effect with sub-tasks and
TrapBloon). Banana Farm and Engineer sales with pending RandomFires stay native; a CreateTower fired by a sold
Engineer's pending RandomFire (its `user_tower`) draws the `side<i>.clock_seed` seed as `towers.create_tower` does
for a parent missing from `side.towers` (`fs_subtowers.cpp create_subtower`, a one-line shared edit).

**B-10 native.** An upgrade whose TowerUpgrade sets `TargetingMode` on a tower with TowerModifier tasks (Sub and
Village tier-4 upgrades) no longer refuses its lifecycle: `fs_actions.cpp apply_upgrade` fires the previous
PlacementFiringSequence with the new weapons, then `fs_modifiers.cpp end_upgrade_shot_modifiers` ends the
TerminateOnUserUpgrade TowerModifier tasks that shot created (ids from `next_id` before the shot, live then pending),
as `engine.towers._fire_on_upgrade_target_mode` does; the static lifecycle reason "upgrade TargetingMode with
TowerModifier tasks" is gone (`test_modifiers_native.py::test_upgrade_set_target_mode_with_tower_modifiers`: both
fields, four such upgrades, four modifier tasks ended, every tick digest-equal and native).

**Temple precheck.** An UpgradeTower to a Temple runs its tick on Python when a status-capable tower (or one a bloon
status references) stands within twice the Sacrifice TargetRange (`fs_actions.cpp sacrifice_unsafe`, mirrored by
`bridge._sacrifice_unsafe` / `due_action_reason`): the sacrificed tower's GoneTower is not built natively (package 1 /
cpp-air2's shared GoneTower index). The sacrificed status towers' projectiles then stay on Python until they expire
("task: projectile of a removed tower with StatusEffect tasks", as after a sale). **[pkg6+]** Gone since the cpp-air2
merge: the sacrificed towers' GoneTower is the shared `Bloons::gone` entry, so `sacrifice_unsafe`,
`bridge._sacrifice_unsafe` and `test_sweep_native.py`'s `KNOWN_FOLLOW_ON` were removed (§9.13).

**Sweep (final build, `tools/sweep_towers.py` / `test_sweep_native.py::test_digest_sweep`, 1200 ticks, digests every
tick, park + a rotating map).** Sub 91 / 91 and Village 91 / 91 digest-equal with no Python tick (the tier-4 upgrades
now native); Super 91 / 91 digest-equal, 61 with no Python tick and 30 with known Python ticks (62 Temple action ticks
+ 528 GoneTower projectile ticks over the run, `KNOWN_ACTION_TICKS` / `KNOWN_FOLLOW_ON` of the test); Mortar, Spike
Factory, Glue, Engineer (70 compiling), Ninja, Apprentice (70 compiling), Bomb, Bloonchipper, Boomerang, Tack,
Dartling, Ace: every compiling sequence digest-equal (slow test passed). `tests/fast/sweep_verdicts.json` regenerated
(unchanged). The sweep tally ranks `-mix` verdicts (KeyError `'py-mix'` on a sequence solo-run on its second map).

**CI streams.** `diff_streams.py --preset fast`: every stream equal, meta streams 100 % native on all six maps (2
TowerPower_Boost ticks on hydro_dam), random park s3 7.2 % (Cobra), random the_rift s5 99.5 %; the allowlist was
unchanged. `--preset slow`: all 24 streams equal (meta to round 18: park 99.1 %, mine 89.2 %, interchange 94.0 %, the_rift
66.5 %, swamp 64.6 %, hydro_dam 49.7 % native); the remaining Python ticks are projectiles whose reference is not a tower
(power projectiles such as the Red Hot Spikes piles, activated once per meta stream: "task: projectile reference", 92k
ticks, package 8), Cobra BloonAdjustment / BoostReducer / PlayerDamage (tower flags and specs, package 9) and the
package-8 power actions; the stale package-3 entries (ChainTasks, TimerFire, RestoreAmmo, Spike Factory type and
placement, "PlaceTower ... lifecycle not native") were dropped (11 entries left).

**Pool.** `tools/train_smoke.py --matches 12 --workers 6 --maps hydro_dam,park,mine,interchange,swamp,the_rift
--rounds 14 --seed 27 --check-digests`: exit 0, no PoolError, 2 matches re-run on Python digest-equal (7,687 ticks/s
aggregate on 6 workers while two slow sweeps ran on the same machine).

**Gating tests.** The "unported tower" examples of `test_native_gating.py` / `test_full_tick.py` / `test_pool.py`
stay the Ice Tower (still the one loadout type outside the native set on this branch; Spike Factory was never used
there). When cpp-status2 makes the Ice Tower native, the `spec` examples can use a refused Cobra tier (`(0, 0)`
BloonAdjustment, `(1, 1)` PlayerDamage) and the `tower_type` examples a type removed through
`BLOONSIM_NATIVE_TOWERS`.

**Still refused (owner / reason):** ChangeSubtaskEnabled (Heli x/4, whose RedeployTower is `binary_only` in the
reference: it only reports unimplemented, so the tier stays refused; the runtime `private["disabled_tasks"]` is not
modelled), the Cobra tasks BloonAdjustment / BoostReducer / PlayerDamage (player-level counters, the round reducers
and the PlayerDamage network message: Cobra compiles 5 / 91), TransferGame / RedeployTower (`binary_only`), Engineer
4/x (the Bloon Trap's RBEProjectile > Collectable rbe_money: package 5 / 2), a BloonSpawnedEvent child other than a
StatusEffect (none in the data), an upgrade of a tower with `removed_slots` (a Temple's crosspath after the
sacrifice; native since C8-1, §9.5) and an upgrade to a Temple near status towers (above) run their tick on Python. A sold Spike Factory's spikes (GoneTower on status projectiles) stay on Python
until they expire (package 1's support check).

**Verification.** `tools/diff_engines.py --strict --every 1 --native-towers all`: zoos `tasks_timers` (Tack 2/4,
Bomb 2/4 and 4/2, Chipper 2/4, abilities begun), `tasks_chain` (Apprentice, Village 4/1, Engineer 3/2),
`tasks_weapons` (Dartling 2/4 and 4/1, Boomerang 4/2, Sub 2/3), `tasks_spawn` (Ninja 2/4, Spike Factory 2/4 and
4/2, Mortar 2/4), 1200 ticks each: no divergence, every tick native. `tests/fast/test_tasks_native.py`: synthetic
towers (the real data's task trees grafted onto a Dart 0/0 weapon of a private GameData) every tick for 600 ticks
(3,600 slow); the four zoos (fast every 5 ticks, slow every tick for 2400); Dartling / Tack / Mortar / Village /
Ninja / Sub zoos with abilities; a Ninja state imported mid-Sabotage; every upgrade sequence of Dartling, Tack,
Mortar, Village, Super, Bomb, Spike Factory, Glue, Sub, Chipper, Boomerang, Ninja with abilities (slow); seeded
random action streams (placements, upgrades along compiling sequences, UseAbility, sales, sends; three loadouts,
3000 ticks every tick, slow); a farm sold with pending RandomFires; the Temple upgrade with victims of both
categories. `tests/fast/test_subtowers_native.py`: the real-data Engineer (sentries, foam, Overclock; every compiling
sequence, slow).

**Speed.** The package-3 zoos from their start state (both fields, rounds 25..28 with sends, abilities begun),
`Rollout` 3000 ticks against `Match(core="py")` 300 ticks, same machine as section 10 with two test runs in the
background: `tasks_timers` 28,267 vs 239 ticks/s (x118), `tasks_chain` 32,408 vs 514 (x63), `tasks_weapons` 24,000
vs 425 (x57), `tasks_spawn` (180-spike Spike Storms) 13,338 vs 42 (x314); every tick native.

**Python reference notes.** `engine.tasks.core._find_nearest_path` (core.py:1048) squares with `np.float32 ** 2`,
which is libm `powf(x, 2)`: not always the correctly rounded `x * x` (about 0.6% of inputs differ by one ulp; the
game's float multiply would round correctly). `fs_tasks.cpp np_square_pow` mirrors it with a volatile exponent so
LLVM cannot rewrite it into a multiply; it showed as a 1-ulp target difference in Spike Storm (range 625). Suspected
reference bug: report, do not change. `engine.tasks.core.random_fire` builds the `rf` dict before the wait draw and
clears FireFullRange after it (harmless). DamageSpread's overkill instance has params `{"Kill": True,
"flag_0x74": True}` (no "Status" key). `gd.load_game_data` memoizes the GameData: a test that patches
`gd._resolved` must build its own (`build_game_data`).

### 9.10 Package 8 status: powers (2026-10-18, branch `cpp-powers`)

**Package 8 status.** `bloonsim/cpp/full/fs_powers.cpp` / `fs_powers.h` (rows B-140..B-149 of `cpp_resync_b.md` and
A-62, A-63, A-66..A-69 of `cpp_resync_a.md`, marked `[pkg8]`); routing in `bloonsim/fast/powers.py`:

| category | native | refused (reason) |
|---|---|---|
| Tower | Boost, ImprovedBoost, IntenseBoost, LongBoost, Empowered, PopBoost, RangeBoost (B-142); BigBloonBeatdown, BigBloonBuster, BigBloonSlow, CamoShred, DamageBoost (B-143: TargetAll / ApplyOnSpawn statuses, live `status_on_spawn`); MegaBoost (B-145: the seeded free upgrade pass, `pw_precheck` checks every upgrade of the pass before the tick); Snipe (B-144: `strongest_bloon` = GetStrongestBloon, the Effect sub-task with its TaskSpec embedded) | - |
| Track | RedHotSpikes, BetterBundles, EvenBetterBundles, BestBundles, MonkeyGlue, LotsOfGlue, MonkeyAcid (B-146: drop point, transient power tower, `power_context`); ExplodingMegaPineapples, LightningBolts, GlueStorm, SpikeStorm, Juggerlanche, Shield (B-147: `instant_use_position`, package 3's TimerFire / AoE Duration / ChainTasks / RandomFire, fs_powers.cpp FireOverTime / ScreenWipe / CreateAtPathPoint with the counted power tower) | - |
| Sabotage | all 13 (B-148, Knock Out's picked tower, the profile tasks and UI gates) | - |
| Economy | all 13 (B-149) | - |
| Bloon | all 14 (B-140 / B-141: `pw_apply_at_spawn` = `powers_bloon.apply_at_spawn`, upkeep with RemoveModifier, Mega Boost's modifier, Camo Regrow Efficiency on the generic Self branch) | - |

Only the cards without a weapon (BLANK, Bounty, ...) are refused ("no weapon"). Live tasks fired without a task
reference (Snipe's Effect) carry the TaskSpec: `TaskNode::obj` (static.py, power weapons only) -> `LiveTask::emb`,
the last entry of every package-3 live tuple (`bridge._live_pack` / `fast/powers.py live_ref`); package-3 live tasks
of a `("weapon", ...)` reference (Pineapples' TimerFire, Glue Storm's AoE, the bolts' chains) import too. Shield's
exit points are `powers_track.shield_points`, computed by `static.ensure_map` (add_map's optional 8th argument).

A Mega Boost pass that reaches a non-native upgrade spec (e.g. Cobra 1/1 -> 2/1 or 1/2; the Engineer 4/0 of the
first test is native since C8-4), an upgrade of a sub-tower, or that shares
its tick with a tower action of the caster runs that tick on Python (`fast/powers.py:mega_reason` names it). The C++
fix of B-141: a second speed spawn modifier no longer replaces the first (Python and the game keep the first), and
`pop_one` no longer reads `back()` of an empty Regen history (an upgraded regrow bloon).

**Tests.** `tools/diff_engines.py --strict --every 1`: zoos `power_bloon` (round 26, park: every Bloon power, sends
with camo / regrow, rank-ups of natural and sent bloons, Ceramics into halved sent MOABs) and `power_bloon2` (round
32, mine), `power_mega`, `power_instant` (Glue Storm, Spike Storm, Pineapples, three Snipes; 2400 ticks) and
`power_live` (Lightning Bolts x3, Juggerlanche x2, Shield; 2400 ticks), every tick native, no divergence.
`tests/fast/test_powers_native.py` (zoos, the Snipe target, live track / embedded-spec round trips, Bloon power
effects, Mega Boost pass / refusals, state round trips with an in-flight `bloon_boost`, the random power stream now
with every Bloon power), `tests/powers/test_bloon_powers.py` (routing: every Bloon power native, empty Regen history
and overlapping speed modifiers digest-equal, an unreadable filter refused).

**Throughput.** Strict C++ `Rollout` over the whole zoo (2400 ticks, both players' activations, digest off) vs the
Python engine on its first 600 ticks, one process, Apple clang 17 build:

| zoo | C++ ticks/s | Python ticks/s | ratio |
|---|---|---|---|
| `power_meta` (Tower Boost + Red Hot Spikes) | 30,600 | 775 | x39 |
| `power_bloon` (round 26, every Bloon power, sends) | 30,600 | 742 | x41 |
| `power_bloon2` (round 32, tiers 3) | 19,900 | 625 | x32 |
| `power_mega` (two Mega Boost passes) | 58,700 | 587 | x100 |
| `power_eco` | 149,700 | 1,688 | x89 |
| `power_instant` (Glue Storm, Spike Storm's 200 spikes, Pineapples, Snipe) | 23,300 | 120 | x194 |
| `power_live` (Lightning Bolts, Juggerlanche, Shield) | 30,000 | 789 | x38 |

A field with a TargetingFilter spawn modifier (a dict param) or any bloon status keeps the GIL (`nogil_field`), as
before. Acceptance (after merging packages 3 and 1+, `_cfull` ABI 15): `tools/train_smoke.py --matches 12 --workers
6 --maps hydro_dam,park,mine,interchange,swamp,the_rift --rounds 10 --seed 111 --check-digests --tower-powers` exits 0
(8,866 aggregate ticks/s, 2 Python checks digest-equal, Tower Boost activations native). `tools/diff_streams.py`
fast and slow presets: every stream equal, the meta streams 100% native; the allowlist lost the two power entries
and "projectile reference" (11 entries), and gained two status reasons the random streams now reach because their
fields no longer sit on Python behind the Red Hot Spikes piles ("GoneTower shared by a status and a live task",
"projectile of a removed tower with StatusEffect tasks").

### 9.11 Tower coverage sweep (2026-10-18, branch `cpp-sweep`)

**Tool.** `tools/sweep_towers.py` lists every tower type of the game data (`load_game_data().towers`: the 22
loadout towers, sub-tower types built by a CreateTower, AircraftList bodies, LaunchAircraft aircraft, powers' track
objects and lobby / test types) and every upgrade sequence (`fast._upgrade_sequences`: 91 purchase orders of the 21
legal combos). Per sequence:

* **compile verdict**: `bridge.spec_reason` (and the list aircraft's `static.compile_aircraft_spec` for Ace / Heli):
  `ok`, or the structured `FallbackReason` (kind `spec` + detail) with the package expected to unlock it. The table is
  committed as `tests/fast/sweep_verdicts.json` (`--write-verdicts`); `tests/fast/test_sweep_native.py` fails when a
  verdict changes, so a package that unlocks or breaks a tier shows up as a diff of that file.
* **digest verdict** (loadout towers, compiling sequences): six sequences per field on both fields along the first
  route, natural round 18 + chunk % 15 with the zoo send queue, on `park` and a rotating other map (mine, interchange,
  the_rift, hydro_dam); one to three more copies per field placed through PlaceTower at 3 % / 25 % / 50 % of the run
  and upgraded through UpgradeTower along a sequence whose prefixes all compile; UseAbility on every ManuallyFired
  tower (first slot at four ticks, each slot explicitly once); SetTargeting cycling the tower's allowed modes and
  SetAimPoint for the Manual modes at six ticks; SendBloons every 10 % of the run. The Python `Match` and a `Rollout`
  (`BLOONSIM_NATIVE_TOWERS=all`) are compared by `state_digest` every tick for 1200 ticks; a chunk that is not
  digest-equal with zero Python ticks is re-run one sequence at a time, and a divergence is explained by
  `tools/diff_engines.py` (first divergent tick, trace view and state fields) in the JSON. `--towers`, `--ticks`,
  `--maps`, `--round`, `--quick`, `--verdicts-only`, `--merge`.

**Result (main 8178ef1 + this branch).** Every compiling sequence of every loadout tower is digest-equal every tick
with no Python tick (1099 compiling sequences of 19 towers, 2 maps each; Ice Tower, Spike Factory and the Engineer
compile at no sequence). Package 3 / 8 merges: re-run `--write-verdicts` and the digest sweep for the unlocked tiers.
Note: the Ninja's Shadow Double never fires in real play (its slot is inactive at every tier); the sweep exercises
it only through the `begin_shadow` package-7 tests. No C++ fix and no new refusal was needed. The four towers no
package had claimed whose every compiling sequence passed join the native set as `static.PACKAGE9_TOWER_TYPES`
(sweep-verified): **Glue Gunner** (19 / 91), **Sniper** (70 / 91), **Mortar** (91 / 91), **Cobra** (5 / 91). They
were also swept at round 3 for 3600 ticks on hydro_dam (two or three round transitions inside the run:
AllowFiringOnlyOnRoundStart / ReloadOnRoundStart paths), digest-equal. Ice Tower, Spike Factory and the Engineer
compile at no sequence and stay outside the set (the Ice Tower stays the gating tests' unported example).

**CI streams (`tools/diff_streams.py`).** The allowlist entries `PlaceTower <Bloonchipper | BombTower |
BoomerangThrower | MonkeyBuccaneer | SuperMonkey | TackTower | GlueGunner> (lifecycle not native ... or no map mask)`
were misattributed. Each of those placements is native (empty base life reason, park and the_rift have masks).
`fs_actions.cpp tower_actions_precheck` refused the tick because of the other player's action in the same tick, either
an UpgradeTower to a refused tier or a SellTower of a status / RandomFire tower. The old `bridge.due_action_reason`
returned the first due PlaceTower whatever refused the tick. It now names the refused action, the same way as the
precheck: a placement only for its own reasons (type, life reason, missing mask), an UpgradeTower only when the next
purchase is legal and refused, an unknown id skipped (rejected natively) except an unknown-id upgrade after a placement
on that field (`tests/fast/test_sweep_native.py::test_precheck_refusal_names_the_refused_action`). Random loadouts are
drawn from the native set, so the four new types re-rolled them: the fast preset's `the_rift` seed 2 became
Cobra-heavy (1.2 % native: Cobra 2/x+ is package 3), replaced by seed 5 (97.8 %, Sniper and Mortar in the loadouts).
New allowlisted reasons: `task: randomfire of a removed tower` (a sold Mortar's pending RandomFire) and, in random
streams, the Cobra's package-3 tiers (`tower flags ['bloon_adjustment' / 'boost_reducer']` after a BloonAdjustment /
BoostReducer ran on Python). No stream diverged.

Tower x combo grid (generated: `tools/sweep_towers.py --merge ...`; a cell aggregates the purchase orders of a combo):

| tower | native | ok / seqs | eq | 0/0 | 1/0 | 2/0 | 3/0 | 4/0 | 0/1 | 1/1 | 2/1 | 3/1 | 4/1 | 0/2 | 1/2 | 2/2 | 3/2 | 4/2 | 0/3 | 1/3 | 2/3 | 0/4 | 1/4 | 2/4 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BananaFarm | yes | 91 / 91 | 91 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Bloonchipper | yes | 70 / 91 | 70 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | TF | TF | TF |
| BombTower | yes | 70 / 91 | 70 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | TF | TF | TF |
| BoomerangThrower | yes | 70 / 91 | 70 | ✓ | ✓ | ✓ | ✓ | RA | ✓ | ✓ | ✓ | ✓ | RA | ✓ | ✓ | ✓ | ✓ | RA | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| CobraMonkey | yes | 5 / 91 | 5 | ✓ | ✓ | BA | BR | BR | ✓ | ✓ | BA | BR | BR | PD | PD | PD | BR | BR | BR | BR | BR | BR | BR | BR |
| DartMonkey | yes | 91 / 91 | 91 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| DartlingGun | yes | 49 / 91 | 49 | ✓ | ✓ | ✓ | ✓ | RI | ✓ | ✓ | ✓ | ✓ | RI | ✓ | ✓ | ✓ | ✓ | RI | ✓ | ✓ | ✓ | EW | EW | EW |
| GlueGunner | yes | 19 / 91 | 19 | ✓ | ✓ | ✓ | RS | RS | ✓ | ✓ | ✓ | RS | RS | ✓ | ✓ | ✓ | RS | RS | RS | RS | RS | RS | RS | RS |
| HeliPilot | yes | 70 / 91 | 70 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | RT | RT | RT |
| IceTower |  | 0 / 91 | - | RS | RS | RS | RS | VF | RS | RS | RS | RS | VF | RS | RS | RS | RS | VF | IS | IS | IS | IS | IS | IS |
| MonkeyAce | yes | 5 / 91 | 5 | ✓ | ✓ | ✓ | ✓ | ✓ | TF | TF | TF | TF | TF | TF | TF | TF | TF | TF | TF | TF | TF | TF | TF | TF |
| MonkeyApprentice | yes | 14 / 91 | 14 | ✓ | ✓ | CT | CT | CT | ✓ | ✓ | CT | CT | CT | ✓ | ✓ | CT | CT | CT | ✓ | ✓ | CT | LA | LA | CT |
| MonkeyBuccaneer | yes | 70 / 91 | 70 | ✓ | ✓ | ✓ | ✓ | LA | ✓ | ✓ | ✓ | ✓ | LA | ✓ | ✓ | ✓ | ✓ | LA | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| MonkeyEngineer |  | 0 / 91 | - | EF | EF | EF | EF | EF | EF | EF | EF | EF | EF | EF | EF | EF | EF | EF | EF | EF | EF | EF | EF | EF |
| MonkeySub | yes | 34 / 91 | 34 | ✓ | ✓ | ✓ | RS | RS | ✓ | ✓ | ✓ | RS | RS | ✓ | ✓ | ✓ | RS | RS | ✓ | ✓ | ✓ | DS | DS | DS |
| MonkeyVillage | yes | 70 / 91 | 70 | ✓ | ✓ | ✓ | ✓ | CT | ✓ | ✓ | ✓ | ✓ | CT | ✓ | ✓ | ✓ | ✓ | CT | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| MortarTower | yes | 91 / 91 | 91 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| NinjaMonkey | yes | 70 / 91 | 70 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | BS | BS | BS |
| SniperMonkey | yes | 70 / 91 | 70 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | LA | LA | LA |
| SpikeFactory |  | 0 / 91 | - | RP | RP | RP | RP | RP | RP | RP | RP | RP | RP | RP | RP | RP | RP | RP | RP | RP | RP | RP | RP | RP |
| SuperMonkey | yes | 70 / 91 | 70 | ✓ | ✓ | ✓ | ✓ | SC | ✓ | ✓ | ✓ | ✓ | SC | ✓ | ✓ | ✓ | ✓ | SC | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| TackTower | yes | 70 / 91 | 70 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | SD | SD | SD |

Other tower types (compile verdict only; sub-tower / aircraft types run inside their parent's zoos):

| type | category | parent | ok / seqs | refusals |
|---|---|---|---|---|
| AcePlane | aircraft | MonkeyAce | 5 / 91 | 86 x aircraft: task:TimerFire |
| AircraftCarrier | launched | MonkeyBuccaneer | 1 / 1 |  |
| BloonPower | other |  | 1 / 1 |  |
| EconomyPower | other |  | 1 / 1 |  |
| ExplodingPineapple | other |  | 0 / 1 | 1 x task:TimerFire |
| HeliPilotAircraft | aircraft | HeliPilot | 70 / 91 | 21 x aircraft: task:RedeployTower |
| MonkeyEngineerSentry | subtower | MonkeyEngineer | 91 / 91 |  |
| MonkeyEngineerSentryTier4 | subtower | MonkeyEngineer | 91 / 91 |  |
| MonkeyFarmer | other |  | 1 / 1 |  |
| PhoenixPlane | launched | MonkeyApprentice | 1 / 1 |  |
| Power | other |  | 1 / 1 |  |
| RoadSpikes | other |  | 1 / 1 |  |
| RoboFarmer | other |  | 1 / 1 |  |
| SabotagePower | other |  | 1 / 1 |  |
| SupplyDropPlane | launched | SniperMonkey | 1 / 1 |  |
| TestTower | other |  | 1 / 1 |  |
| TowerPower | other |  | 1 / 1 |  |
| TrackPower_BestBundles | other |  | 1 / 1 |  |
| TrackPower_BetterBundles | other |  | 1 / 1 |  |
| TrackPower_EvenBetterBundles | other |  | 1 / 1 |  |
| TrackPower_ExplodingMegaPineapples | other |  | 0 / 1 | 1 x task:TimerFire |
| TrackPower_GlueStorm | other |  | 0 / 1 | 1 x AreaOfEffect.Duration |
| TrackPower_Juggerlanche | other |  | 0 / 1 | 1 x task:ScreenWipe |
| TrackPower_LightningBolts | other |  | 0 / 1 | 1 x task:FireOverTime |
| TrackPower_LotsOfGlue | other |  | 1 / 1 |  |
| TrackPower_MonkeyAcid | other |  | 1 / 1 |  |
| TrackPower_MonkeyGlue | other |  | 1 / 1 |  |
| TrackPower_RedHotSpikes | other |  | 1 / 1 |  |
| TrackPower_Shield | other |  | 0 / 1 | 1 x task:CreateAtPathPoint |
| TrackPower_SpikeStorm | other |  | 0 / 1 | 1 x RandomFire.OnlyTargetPathLocations |

Refusals of loadout towers by the package expected to unlock them (`3` = remaining task types, in flight; `1+` =
a statuses follow-up no package claims: RemoveStatusEffect (B-121) and the IceShards / ViralFrost weapon fire, the
latter also needs package 3's task layer; `6+` = a package-6 follow-up: launched aircraft (B-161) and Heli x/4
RedeployTower; powers' track objects (`8`) are listed in the table above):

| package | reason | towers (sequences) |
|---|---|---|
| 1+ | `task:RemoveStatusEffect` | GlueGunner 72, IceTower 34, MonkeySub 36 ([pkg1+] ported: §9.12) |
| 1+/3 | `StatusEffect:IceShards (weapon status fire)` | IceTower 36 ([pkg1+] ported: §9.12) |
| 1+/3 | `StatusEffect:ViralFrost (weapon status fire)` | IceTower 21 ([pkg1+] ported: §9.12) |
| 3 | `Effect with sub-tasks` | MonkeyEngineer 91 |
| 3 | `MultiFire.ShotDelay` | TackTower 21 |
| 3 | `RandomFire.OnlyTargetPathLocations` | SpikeFactory 91 |
| 3 | `aircraft: task:TimerFire` | MonkeyAce 86 |
| 3 | `task:BloonAdjustment` | CobraMonkey 4 |
| 3 | `task:BloonSpawnedEvent` | NinjaMonkey 21 |
| 3 | `task:BoostReducer` | CobraMonkey 72 |
| 3 | `task:ChainTasks` | MonkeyApprentice 71, MonkeyVillage 21 |
| 3 | `task:DamageSpread` | MonkeySub 21 |
| 3 | `task:EnableWeaponSlot` | DartlingGun 21 |
| 3 | `task:PlayerDamage` | CobraMonkey 10 |
| 3 | `task:RayIntersect` | DartlingGun 21 |
| 3 | `task:RestoreAmmo` | BoomerangThrower 21 |
| 3 | `task:Sacrifice` | SuperMonkey 21 |
| 3 | `task:TimerFire` | Bloonchipper 21, BombTower 21 |
| 6+ | `aircraft: task:RedeployTower` | HeliPilot 21 |
| 6+ | `task:LaunchAircraft` | MonkeyApprentice 6, MonkeyBuccaneer 21, SniperMonkey 21 |

Legend: ✓ every purchase order digest-equal with no Python tick; ✗ diverged (alone); ✗m only in a mix; P digest-equal with Python ticks; E an engine raised; `k/n` = k of n orders; codes = refused by the spec (CT ChainTasks, TF TimerFire, SD ShotDelay, AD AreaOfEffect.Duration, DS DamageSpread, EW EnableWeaponSlot, RA RestoreAmmo, CS ChangeSubtaskEnabled, TB TrapBloon, BS BloonSpawnedEvent, EF Effect with sub-tasks, BR BoostReducer, PD PlayerDamage, BA BloonAdjustment, TG TransferGame, SC Sacrifice, RP OnlyTargetPathLocations, RI RayIntersect, LA LaunchAircraft, RT RedeployTower, RS RemoveStatusEffect, IS IceShards, VF ViralFrost, AC aircraft).

### 9.12 Package 1+ status: weapon status fire and RemoveStatusEffect (2026-10-18, branch `cpp-status2`)

**What runs natively now** (rows `[pkg1+]` in `cpp_resync_a.md` A-10 / A-46 / A-49 and `cpp_resync_b.md` B-121):

* **IceShards fire** (`CWeaponStatusEffect::FireWeapon`): `fs_status.cpp wse_fire` -> `fs_weapons.cpp fire_from_bloon`,
  a port of `engine.weapons.fire_from_bloon`: the clone of the user tower's slot 3 fires at the bloon (root tasks start
  at the bloon, direction = bloon - `CBaseTower::GetLaunchPosition` summed with no field origin, exactly as the
  reference calls `launch_position(gd, tower)`; heading from the launch point; the fire-time snapshot without per-fire
  modifiers; the spec's DisabledTasks; the tower's weapon state untouched); the live tasks the fire created (side tasks
  and pending tasks appended during the fire) get `private["wse_src"] = (bloon id, 0x200)` (a native projectile
  private key now: `static.NATIVE_PROJECTILE_PRIVATE`). A missing tower reports `weapon_status_without_tower`.
* **ViralFrost spread** (`CViralFrostStatusEffect::FireWeapon`): `viral_fire` + `last_bloon` (GetLastBloon(pos, 8):
  `rows_in_range` with camo and underground allowed, in grid scan order (the grid of this tick, built lazily in the
  BLOONS phase exactly as `ctx.scratch`), types immune to ViralFrost skipped, the best replaced unless the candidate is
  strictly ahead), the strictly-behind test, a ViralFrost target ends the chain, else slot 4's clone (Ice + ViralFrost)
  fires at the target, its Ice takes this remaining time (no longer permanent), its ViralFrost `depth - 1` and this
  remaining time; this effect's depth = 0 (a missing tower returns before the reset, as the reference).
* **The status-pass re-queue** (`status.iter_status_ids`): `fs_bloons.cpp` counts the status entries before / after each
  bloon's walk while a ViralFrost is on the field (`interleave`); when they grew, the later rows that now carry a status
  join this pass in vector order (so a chain can run several hops in one tick, as in the reference).
* **RemoveStatusEffect** (B-121): this branch first ported it as its own node code (96, `do_remove_status_task`);
  package 3 ports the same rule as `TT3_REMOVE_STATUS` (`fs_tasks.cpp do_remove_status` -> `fs_status.cpp
  remove_status_named`, `static._c_remove_status`), so at the merge of main the package 3 compiler and C++ case were
  kept and code 96 dropped (same semantics: hit row alive, the Camo / Regen columns, then `RemoveStatusEffect(bit)`;
  an unknown Status name stays refused).
* `bridge._status_reason` no longer refuses IceShards with a live tower or ViralFrost with depth > 0 (the source tower
  is on the field, so `_tower_reason` has checked its type and spec); `static._node` compiles IceShards / ViralFrost
  StatusEffect tasks. `_cfull` ABI 14 after the package 3 merge (package 3 = 12, cpp-powers = 13; the weapon-status
  nodes and the projectile private `wse_src`).

**Coverage.** Compile verdicts (`tests/fast/sweep_verdicts.json` regenerated): **Ice Tower 91 / 91** (was 0),
**Glue Gunner 70 / 91** (was 19; x/4 refused by `AreaOfEffect.Duration`, package 3), **Monkey Sub 70 / 91** (was 34;
x/4 `task:DamageSpread`, package 3). Digest sweep (`tools/sweep_towers.py --towers IceTower,GlueGunner,MonkeySub`, both
fields, park + a rotating map, 1200 ticks, digests every tick): Glue 70 / 70 and Ice 91 / 91 digest-equal with no
Python tick; **Sub 70 / 70 digest-equal**, 40 with no Python tick: the other 30 (`py` 12, `py-mix` 18, chunks 0, 3, 4,
5 and 9) run exactly one Python tick per in-run upgrade into 4/0, 4/1 or 4/2 (the 15 orders), the UpgradeTower action
tick that `bridge.due_action_reason` refuses with the existing lifecycle reason `upgrade TargetingMode with
TowerModifier tasks` (B-10; a package 0b / 4 refusal, not a status one); the same towers placed at 4/x run natively.
No run diverged.

**After the package 3 merge** (main 957f072: AreaOfEffect.Duration, DamageSpread and the upgrade lifecycles native):
compile verdicts regenerated, **Ice, Glue and Sub 91 / 91** each; the re-sweep (`tools/sweep_towers.py --towers
GlueGunner,MonkeySub,IceTower`, same settings, 32 runs per tower) is **91 / 91 digest-equal with no Python tick for all
three** (Glue x/4 and Sub x/4 included; the Sub's 4/x upgrade lifecycle refusal is gone, every Sub sequence's lifecycle
compiles). The Ice Tower joins the native set as `static.PACKAGE10_TOWER_TYPES` (one union line in `bridge.py`);
the gating, full-tick and pool tests' unported example is Cobra 3/x and x/3 (`task:BoostReducer`, still refused after
package 3, which makes every zoo tower type native; the pool's up-front `tower_type` refusal leaves the Cobra out
through `BLOONSIM_NATIVE_TOWERS`).

**Tests.** `tests/fast/test_ice_native.py`: zoos `ice`, `ice_viral`, `ice_shards`, `ice_abs` (Absolute Zero begun),
`glue_rs`, `sub_rs`, `ice_glue_sub` (`tests/fast/zoos.py`, with the new `camo_regrow` prelude: camo / regrow sent waves
and MOABs in place of the zoo sends) digest-equal every tick with no Python tick, each checking that the behaviour
occurred (viral passes with depth < 50, shards carrying `wse_src`, Strong Glue, camo / regrow bloons); long runs
(3600 ticks, slow); the `wse_src` import / export round trip; a seeded random action stream (Ice / Glue / Sub
placements, upgrades along the natively applied tiers, abilities, camo / regrow sends: 3000 ticks, slow).
`test_status_native.py::test_weapon_status_native` replaces the refusal test. `tools/diff_engines.py --zoo <name>
--strict --every 1 --ticks 1800`: no divergence on all seven zoos.

**Still refused / not covered.** Sales stay a reason to fall back when a sold tower's projectile carries StatusEffect
tasks (`gone_tower`, unchanged from package 1; **[pkg6+]** native since the cpp-air2 merge, §9.13). A removed tower's IceShards / ViralFrost clone still fires in the game
but not in the reference (`weapon_status_without_tower` is reported by both engines). Glue x/4 and Sub x/4 are native
since the package 3 merge.

### 9.13 Package 6+ status: launched aircraft (2026-10-18, branch `cpp-air2`)

**Package 6+ status.** LaunchAircraft and the planes it launches run natively in `fs_aircraft.cpp` (rows B-06, B-11,
B-25, B-161, B-162, B-165 marked `[pkg6+]` in `cpp_resync_b.md`; `_cfull` ABI 21):

- the LaunchAircraft task (code 60 `TT_LAUNCH_AIRCRAFT`, node `AirLaunch` from `static._c_launch_aircraft`, run by
  `launch_aircraft` through `air_run_task`): PathOrigin / task position, MaxAircraft against every aircraft child of the
  user tower, the plane created with its own `(Aircraft, ())` spec (`launched` flag first, weapons, round-start reset,
  placement sequence), `_new_state`, the user tower's camo, the world-origin start, one MINSTD step of the user tower
  copied to the plane, the custom path (two user-tower draws per Path entry) / the curve set-up / the unit path;
- flight: curve flight for carriers (`curve_flight`, the 300-sample `bez_cache`, `generate_curve_to_target` from
  `find_target_from_parent_mode`, removal without a new target; the caches are immutable and shared by clones), Supply
  Drop custom paths (`AirSt::custom_path`), TerminateAtEndOfPath, Duration (`lifetime_left` every enabled tick, removal
  at `elapsed >= Duration`), all removals through `remove_tower` in the same tick (`process_flying`); the RedeployTower
  flight mode (zero move, reported unimplemented, as Python) and the RedeployTower task (code 61 `TT_AIR_REPORT`, a
  report only, Python's `binary_only`);
- **one shared GoneTower per removal**: `remove_tower` builds one `Bloons::gone` entry and stores its index in the
  statuses and in every surviving projectile's `private["gone_tower"]` (`fs_io.cpp` converts it to one shared Python
  `GoneTower` on export and back on import, identity kept; `fs_status.cpp do_status_task` applies a removed tower's
  projectile statuses with it). The Python-object `make_gone_tower` is gone and the sale precheck no longer refuses
  sales whose GoneTower a status or a status projectile reads (Heli x/3 Downdraft, Ace 4/0 Spectre, carrier strafes:
  zoo `air_sale`).

**Native.** Every compiling sequence of the five aircraft towers, digest-equal every tick with zero Python ticks
(`tools/sweep_towers.py`, 1200 ticks per chunk on park + a rotating map): Apprentice 20 / 91 (x/4 Phoenix), Sniper
91 / 91 (x/4 Supply Drop), Buccaneer 91 / 91 (4/x Aircraft Carrier), Heli 70 / 91, Ace 5 / 91. The 9.11 refusal rows
`6+` (LaunchAircraft, aircraft RedeployTower) are gone.

**Still on Python / refused.** Apprentice ChainTasks 71, Heli x/4 `aircraft: task:ChangeSubtaskEnabled` 21 (then its
LivesRange collectables), Ace aircraft TimerFire 86: package 3. [C8-2, 2026-10-19: the rest of this paragraph as first
written is stale.] At the merge a pending RandomFire that would take a removed tower or plane as its `user_tower` was
not carried natively; since the package 3 / `cpp-air2` merges it is (`ColTask::user_tower`, one shared `Tower` copy,
and the shared `Bloons::gone` entry in `fs_actions.cpp remove_tower`; `cpp_resync_b.md` B-11 records the drop of
`air_tick_native` and of the RandomFire part of `air_action_native`). The sale of a RandomFire tower or one with a live
RandomFire, a Sniper x/4 sale with its Supply Drop alive, and a Supply Drop removed with a RandomFire pending are all
native: `tests/fast/test_aircraft_launched.py::test_supply_drop_sale_with_pending_randomfire` (300 ticks after the
sale, digest-equal every tick, zero Python ticks, the plane observed as `user_tower`) and `test_tasks_native.py` (farm
sales with pending RandomFires). What is left of the sale refusal: a non-zero RoundSellPriceModifier (refused on
purpose, dead under the data, §9.5) and `air_action_native`'s / `bridge.due_action_reason`'s residual test for a child
that is neither a flying list aircraft nor a sub-tower (no data produces one; kept because it names a real gap if the
data changes). CI label: "SellTower (RoundSellPriceModifier, or a child the C++ engine does not carry)".

**Verification.** `tools/diff_engines.py --strict --every 1`, all ticks native, no divergence: zoos `phoenix` 1800,
`supply_drop` 1200, `carrier` 1800, `air_sale` 900. `tests/fast/test_aircraft_launched.py` (11 fast, 3 slow: each
launch zoo over its whole length every tick), `tests/fast/test_native_gating.py`, `tests/fast/sweep_verdicts.json`
regenerated; `tools/diff_streams.py --preset fast` equal on all 8 streams (allowlist follows the renamed SellTower
reason).

**Speed** (best of 3, `Rollout` vs `Match.step`, this machine): `phoenix` 405 -> 31,200 ticks/s (x77), `supply_drop`
816 -> 45,300 (x56), `carrier` 117 -> 9,200 (x78; two Aircraft Carrier towers with up to 3 planes each, round 25).

### 9.14 C8 towers: Engineer 4/x native; Heli x/4 and Cobra 2/x+ refused on purpose (2026-10-19, branch `sim-c8-towers`)

Design: `docs/simulator/C8_C9_PLAN_2026-10-19.md` §3 C8-4 / C8-5 / C8-6. ABI 17 unchanged (no pack, key or network
change: the new context field is internal), no new flag, FMA check clean.

**Native: Engineer 4/x Bloon Trap cash** (`RBEProjectile > Collectable`, the 21 refused sequences; rows B-93, B-103,
B-136 of `cpp_resync_b.md`):

- `fs_decl.h TCtx` += `has_rbe_money / rbe_money` (appended). `fs_projectiles.cpp terminate`, RBE branch
  (`CRBELimitedProjectile::Terminate` @0x10038e23c, `projectiles.py:terminate:532-540`): the terminate children get
  `extra["rbe_money"] = float(private["rbe_cur"])`, read from the typed mirror `mv.rbe_cur` and passed through
  `run_proj_children` (two trailing parameters; every other caller keeps the defaults).
- `fs_collectables.cpp fire_collectable` (`collectables._values_at_fire:139-148`): with `rbe_money` set,
  `lo = hi = f32(rbe_money)`, then MoneyRangeIncreasePerRound and the two tower-RNG draws exactly as before.
- `static._c_projectile`: the `RBEProjectile>Collectable (rbe_money)` refusal is removed (and its `WAVE2_TASK_TYPES`
  entry).
- **A sold Engineer's trap** (`fs_tasks.cpp do_trap`): the reference keeps trapping with the projectile's
  `private["gone_tower"]` when the user tower is gone (`special.py:trap_bloon:320-326`, real trace wattle_resorts tick
  33125); `do_trap` returned on a missing tower. It now reads the shared `Bloons::gone` index that `remove_tower`
  writes and bumps only that GoneTower's `pops_by_tower` (a GoneTower has no `parent_id`). A trap that fills after its
  Engineer's sale pays a pickup without a tower (no RNG draws, the `Collectable without tower` report, as Python).
  `static.STATUS_SPECS` has no reader; the old "a sold tower's trap stays on Python" notes were stale.

The Mega Boost refusal example of §9.10 (`test_mega_boost_pass`) moved from Engineer 3/0 -> 4/0 to Cobra 1/1 -> 2/1 or
1/2.

**Verification.** Zoo `engineer_trap` (`MonkeyEngineer@4/0`, `@4/2`, `@2/4`, `DartMonkey@2/2`, round 27, park,
`camo_regrow` prelude): `tools/diff_engines.py --zoo engineer_trap --strict --every 1 --ticks 1800`, all 1800 ticks
native, no divergence (three traps fill and pay 331 / 309 / 252, rbe_cur past MaxRBE 250).
`tests/fast/test_collect_native.py`: `test_engineer_trap_compiles` (91 / 91), `test_engineer_trap_cash_native` (2100
ticks every tick: player 0 clicks its first pickup with CollectAt, the others pay on expiry), and
`test_engineer_trap_sold_engineer_native` (Engineers sold with a part-filled trap at +90 and just before a fill at
+1100; pops of the sold id 8 -> >100 through the GoneTower; a tower-less pickup; with `do_trap`'s gone path disabled
it diverges at tick 109). `tools/sweep_towers.py --towers MonkeyEngineer`: 91 / 91 `eq` (32 chunks, 1200 ticks every
tick, park + the rotating map, 0 Python ticks); `--write-verdicts`: Engineer 70 -> 91 (the 21
`spec: RBEProjectile>Collectable (rbe_money)` entries move to `ok`), nothing else changed. Every `FIXED` zoo plus
`meta` and groups 0 / 5 / 7 (63, a superset of the 53 of §10.9) strict every tick for 1800 ticks: all native, no
divergence. `tests/fast -m "not slow"` 327 passed / 37 skipped (326 + the verdict test after the regenerated table), `tests/conformance tests/ci -m "not
slow"` 1205 passed / 23 xfailed, `tools/diff_streams.py --preset fast` 8 / 8 equal (exit 0, allowlist unchanged).
Board digests unchanged: park r30 `a26dc0b7b4e25879`, mine r30 `487d7d1cfa79b59a`, interchange r30
`e8fb3f5f095591dc`, dense `da425c7344df6b67`.

**Refused on purpose** (no loadout the bot, the planner, the exploiter pool or the scripted strategies use reaches
them; plan §3 "usage evidence"; schedule them when a recorded human line (D5 / D9) or an exploiter loadout needs them):

| tower tiers | sequences | refusal | what a port needs | size | ABI |
|---|---|---|---|---|---|
| HeliPilot x/4 (Support Chinook) | 21 (Heli 70 / 91) | `aircraft: task:ChangeSubtaskEnabled`, then `Collectable.LivesRange` | `WeaponSt` runtime `disabled_tasks` mirrored to `ws.private` (read by `fire` / `fire_from_bloon`), a `TT_CHANGE_SUBTASK` node and run case, `economy.give_lives` in `fs_match.cpp` (LimitHealth, `>= 1001 -> -2`, LIVES_GAINED, the lives network post) and the lives collect path (rows B-135, A-89, B-176) | ~350 lines, 2 agent-days | bump (`ws.private` key) |
| CobraMonkey 2/x+ | 86 (Cobra 5 / 91) | `task:BoostReducer` 72, `task:PlayerDamage` 10, `task:BloonAdjustment` 4 | the opponent's natural spawns reading the owner's `bloon_adjustment` (MINSTD per spawn counter), power cooldown reducers and `send_unlock_reducers`, the `player_damage` network message + handler with a lives collectable (needs the Heli's `give_lives`), the tower flag keys, x/4 TransferGame (`binary_only`) (rows B-137, A-53, A-56, A-89, A-90) | ~500 lines, 3 agent-days | bump (tower flags, network kind) |

`tests/ci/known_fallbacks.json` keeps the Cobra spec entries for that reason; the Engineer was in no stream loadout,
so the allowlist is unchanged.

### 9.15 sim-lives-native: collectable lives through `give_lives` (2026-10-22, branch `sim-lives-native`)

Branch 1 of `docs/simulator/NATIVE_GAPS_2026-10-22.md` §4.1 (the lives side both tower ports need; §9.16 / §9.17 are
the `sim-heli-chinook` / `sim-cobra` sections). ABI 17 unchanged (no state-tuple change: `ColTask` already carried
`gives_lives` / `lives` / `lives_multiplier` / `limit_health`; the `TCtx` field is internal), FMA check clean.

- `fs_match.cpp` **`i64 give_lives(Ctx& c, int player, i64 amount, bool limit_health)`** (declared in `fs.h` next to
  `lose_lives`) = `match/economy.py give_lives`: nothing once `game_over` (a mirror field is refused earlier by
  `bridge.config_reason`); with the limit, `u32(lives + n) > u32(HealthLimit)` -> `n = HealthLimit - lives` (negative
  when already above the cap); `n >= 0x3E9 -> -2`; `lives += n`; `EV_LIVES_GAINED` (`"lives_gained"`, data `amount`,
  `lives`, player = side = the player; interned in fs_match.cpp only); the `lives` network post as `lose_lives`.
  No stats bump (the reference has none). Returns `n`.
- Pack: `static.RULE_INTS += health_limit`, `RULE_BOOLS += use_single_life` (`fs.h Rules`, read in `fs_io.cpp`), so
  the cap and `collected_lives`' health gain (0 under UseSingleLife) are the rules' values, not constants.
- `fs_collectables.cpp do_collect`: `if (k.lives != 0)` after the cash, before the collected event:
  `n = trunc(f32(f32(lives_multiplier * f32(lives)) * gain))` (`collectables.collected_lives`), then
  `give_lives(c, owner_player, n, limit_health)`. `fire_collectable` reads **`TCtx.has_lives_range_override` /
  `lives_range_override_lo` / `_hi`** (appended to `fs_decl.h TCtx`; `extra["lives_range_override"]`, f32'd) before the
  compiled `LivesRange`; nobody sets it yet (`sim-cobra`'s PlayerDamage node will, on its child's context).
- Python: `static._c_collectable` no longer raises `Collectable.LivesRange` (nor its UseSingleLife variant; the
  `WAVE2_TASK_TYPES` entry is gone); `bridge._col_task_reason` refuses only an embedded `children` tuple
  (`collectable children`), not `gives_lives` / `lives`.

Nothing in the catalogue reaches the new path natively yet: the only LivesRange crates are the Heli x/4 Chinook's
(behind `ChangeSubtaskEnabled`, §9.16) and the Cobra x/2's (behind `PlayerDamage`, §9.17); the Heli / Cobra verdicts of
`sweep_verdicts.json` keep their first reason and do not move.

**Evidence** (`tests/fast/test_collect_native.py`, new section, all digest-equal every tick, `require_native`,
0 Python ticks):

| test | what | result |
|---|---|---|
| `test_imported_lives_crate_native` | `lives_crate_scenario`: farms run on Python until both fields hold a pickup; field 0's gets lives 60 + LimitHealth with player 0 at 140, field 1's lives 2000 without the limit; imported (`check_supported` None) and clicked (CollectAt) | `[(+10, 150)]` for player 0 (the cap), `[-2]` for player 1 (anti-cheat) |
| `test_lives_range_compiles` | the real Chinook lives crate (LivesRange [50, 75]) grafted on a private GameData's Dart Monkey 0/0 weapon | compiles |
| `test_chinook_lives_crate_clicked_native` | the grafted crate fired natively (u2 draw), player 0 clicks each field-0 crate, field-1 crates expire unpaid | gains in [50, 75], several distinct values; none for player 1 |
| `test_lives_crate_limit_health_native` | + LimitHealth, AutoCollect; players at 140 / 400 | first gains (+10 -> 150) and (-250 -> 150); every later total <= 150 |
| `test_lives_crate_anticheat_native` | LivesRange [1500, 1500], AutoCollect | every gain -2 |

`tools/diff_engines.py --scenario tests.fast.test_collect_native:lives_crate_scenario --strict --every 1 --ticks 600`:
337 ticks (player 0 at 140 lives with no defence dies at t573 and the match ends), all native, no divergence. All 69
named zoos `--strict --every 1 --ticks 1800`: 68 equal with every tick native, `group1` stops at tick 0 on the Cobra
refusal (`task:BoostReducer`, as on main). `tools/diff_streams.py --preset fast`: 8 / 8 equal, every fallback known,
allowlist unchanged. Board digests (`tools/prof_boards.py`, fresh cache `scratch/bench_cache_lives`): park / mine /
interchange r30 `a26dc0b7b4e25879` / `487d7d1cfa79b59a` / `e8fb3f5f095591dc`, dense `da425c7344df6b67`, zoo
`1fba55a1e67cf784` (= §10.21); r20 `4ea50972630b6600` / `51790626ce0477ed` / `eaa85d6881602e7c`, identical with
main's built `_cfull` on the same snapshots (the r20 values of §10.21 were taken on its own `bench_cache_c10-tasks`
snapshots, generated by `bench_sim.py --snap-rounds 20,30`; these come from `prof_boards`' `ensure`).
Gates: `tests/fast tests/conformance tests/ci tests/decision tests/live -m "not slow"` 2,095 passed, 37 skipped, 21
xfailed (conformance goldens untouched); `tests/fast -m slow -k collect` 5 passed.

**Exactness traps.** `give_lives`' cap compare is unsigned on the low 32 bits of `lives + n` and `n = cap - lives`
uses the masked cap; a caller passes the *collected* amount (`collected_lives`), not the crate's raw `lives`; the
`lives_range_override` pair is f32'd at the read, as `_values_at_fire` does.

### 9.16 sim-heli-chinook: the Heli x/4 Support Chinook native (2026-10-23, branch `sim-heli-chinook`)

Plan: `docs/simulator/NATIVE_GAPS_2026-10-22.md` §4.1 branch 2 (C8-5), on main after `sim-cobra` (§9.17) took ABI 18
and node codes 47-49. **ABI 18 -> 19** (the weapon tuple's private dict now carries a key the C++ engine reads; a
build without it would ignore the runtime set). FMA check clean. **Heli 70 -> 91 / 91, HeliPilotAircraft 70 -> 91 /
91**: every loadout tier of every tower compiles now; the 21 refused purchase orders (0/4, 1/4, 2/4) pass
`bridge.check_supported` on a planted single-tower state (NATIVE_GAPS §1 method: 91 / 91, `upgrade_native` refuses 0
of the 91 steps).

**What runs natively** (reference `engine/tasks/special.py:280-303`, `engine/weapons.py:670 / 717 / 737`):

| piece | C++ | Python |
|---|---|---|
| `ChangeSubtaskEnabled` (code 46) | `fs_tasks.cpp do_change_subtask`: on the firing tower's firing slot (`TCtx.tower_id` / `weapon_slot`; none, out of range or an empty slot: nothing), `cur` = the runtime set when present else the spec's `DisabledTasks`, minus `ToEnable`, plus `ToDisable`, sorted and deduplicated, written to `priv["disabled_tasks"]` (a list of ints) and to the typed mirror | `static._c_change_subtask` (x3 `to_enable` / `to_disable`); the `WAVE2_TASK_TYPES` entry removed (the dict holds no `fs_tasks.cpp` entry any more) |
| the runtime set | `fs.h WeaponSt::has_disabled` / `disabled_tasks` (mirror of `priv["disabled_tasks"]`; import reads a list / tuple, `None` = the spec's); `fs_weapons.cpp fire` and `fire_from_bloon` read it once before the root-task loop (a root task that changes it does not change the current fire) | `static.NATIVE_WEAPON_PRIVATE` (= `bridge._WPRIV_KEYS`) += `disabled_tasks` |

The task only runs as the collect sub-task of a Chinook crate (aircraft slot 8: root 0 the cash crate 1,750 with
`ToEnable [1], ToDisable [0]`, root 1 the lives crate 50-75 with the reverse, spec `DisabledTasks [1]`); its context
is the crate's owner tower and weapon slot (`run_collect_subtasks`). A crate collected after its aircraft was sold
runs the sub-task with no tower: no flip (the cash and lives are paid, `collectables._collect`). An upgrade of the
parent moves the aircraft's weapon (mirror included, `air_on_parent_upgraded`); a new weapon starts without the set.

**Reachable through UseAbility since `sim-chinook-ability` (2026-10-23, `docs/simulator/CHINOOK_ABILITY_2026-10-23.md`).**
When this branch landed, `UseAbility` on the Heli was `NO_ABILITY` (the parent's own spec has no weapons; the Chinook
is the aircraft's slot 8) and an aircraft id was `NO_SUCH_TOWER`, so the Chinook fired only from a state whose
aircraft weapon was begun (the zoo prelude below). Now a tower whose own spec has no ability fires its live
aircraft's (the aircraft route, both engines): `engine.abilities.aircraft_user` / `use_ability` and
`fs_actions.cpp do_ability` (`aircraft_user`, `aircraft_ability_slots`: ManuallyFired slots without a RedeployTower
root, so slot 7 Redeploy stays `no_ability`). The aircraft is the user tower for the readiness checks and
`begin_firing`. The evidence is the button (`CAbilityButton::FireNextWeapon` @0x10033c15e sends event 25 with the
weapon's own tower, the aircraft, and its slot index) and the mirror handler (@0x10021d4b6: aircraft manager, slot
`ability_index`, `BeginFiring`; weapon types 0xcd / 0xd6, Redeploy / Overclock, skipped). An aircraft id is still
`no_such_tower`: the action names the parent, as the replay mapping does. `TowerView.ability_ready` of the parent
lists the aircraft's slot (`abilities.ability_status`, `fs_obs.cpp ability_ready`). The reaction catalogue reads
`abilities.usable_ability_slots`. ABI unchanged (19). Zoo `chinook_ability` (use at +5, refused in cooldown at
+90, sell in cooldown and re-buy at +120, the fresh aircraft used at +146, the planted 2/4 cooldown over at +420,
Ace Ground Zero through the same route): `tools/diff_engines.py --zoo chinook_ability --strict --every 1 --ticks
1800` all native, no divergence (`test_aircraft_native.py::test_chinook_ability_zoo_every_tick`). Swamp trace: the
43 recorded Chinook uses are derived from their crates (`trace/inputs.py`, a new `CCollectableTask` of a list aircraft
keyed by pointer and owner -> `UseAbility(parent, 8)`). All 43 are accepted. The sim fires each crate in its
recorded frame, and each collection pays 3,500, the recorded cash step. The remaining differences are crate
positions and collection ticks (-32..+23): a v3 trace records no aircraft position (CHINOOK_ABILITY §3).

**Zoo `heli_chinook`** (`tests/fast/zoos.py`): `HeliPilot@0/4`, `@2/4`, `@1/4`, two of each per field, round 25,
park, lives 1,000, cash 50,000, 1800 ticks. New zoo pieces: prelude `chinook` (state only: BeginFiring on every list
aircraft's ManuallyFired slot with a Collectable root, what the ability button does; fired by the first native TOWERS
phase), prelude `chinook_lives@1/4` (the 1/4 aircraft start with the runtime set `[0]`, as after a collected cash
crate: their fire drops lives crates, and the import path is exercised), `collects` (CollectAt on a 4 x 7 grid covering
the field), `sells` / `rebuys` (SellTower of a crosspath's towers, PlaceTower at the nearest legal spot 2 ticks later,
the crosspath bought back one tier per tick; the new ids come from a Python run of the zoo up to the placement,
`rebuy_actions`). Timeline: t0 12 crates (8 cash, 4 lives); +60 player 0 collects (cash +7,000, lives +50..75 per lives crate, sets
`[1] -> [0]` and `[0] -> [1]`); +120 player 0 sells its 0/4 (sets `[0]`), player 1 its 2/4 with their crates pending,
both buy them back to the same crosspath (fresh aircraft, no set); +240 player 1 collects (the sold aircraft's crates
paid, no flip; the survivors flip); +300 every start Heli upgraded on path 1 (0/4 -> 1/4 and 1/4 -> 2/4 keep their
sets, 2/4 -> 3/4 and the sold ids rejected); round 25 bloons and the zoo sends to the end. `tools/diff_engines.py
--zoo heli_chinook --strict --every 1 --ticks 1800`: **all 1800 ticks native, no divergence** (lives 100 as planned
ended the match at t1619 on the sends' leaks: 1,000 runs the full length; the lives crate has no `LimitHealth`, so
there is no cap to reach). `--zoo heli` the same: all 1800 ticks native, no divergence.

**Tests** (`tests/fast/test_aircraft_native.py`, digest-equal every tick, `require_native`, 0 Python ticks):
`test_chinook_zoo_every_tick` (420 ticks of the zoo with its actions; on the C++ export: 12 crates of the two kinds at
t1, the flips of both players, the fresh aircraft of the re-bought Helis, the sets kept through the upgrades, two 1/4
and two 2/4 after them), `test_chinook_placed_and_upgraded_native` (a Heli placed by PlaceTower and upgraded to 0/4 then
2/4 inside the run: no refused UpgradeTower, `upgrade_native` True for 0/3 -> 0/4 and 1/4 -> 2/4),
`test_compile_verdicts` (0/4, 1/4, 2/4 aircraft compile). `test_aircraft_launched.test_compile_verdicts_6p` now
expects the x/4 aircraft to compile.

**Rewired "refused example" tests**: `tests/decision/test_native_guard.py` used the Heli x/4 as the refused tier; an
autouse fixture now refuses it synthetically (`helpers.refuse_tiers(monkeypatch, "HeliPilot", min_tier=4)`, the
`bridge.upgrade_native` memo emptied per test), so the three guards stay pinned for the next unported tier.
`tests/ci/known_fallbacks.json` stays empty (no stream fires the Chinook).

**Verification.** `tools/sweep_towers.py --towers HeliPilot --verdicts-only --write-verdicts`: `sweep_verdicts.json`
moves the 21 `spec: aircraft: task:ChangeSubtaskEnabled` orders of HeliPilot and HeliPilotAircraft to `ok`, nothing
else; `tools/sweep_towers.py --towers HeliPilot` (engine runs): **91 / 91 `eq`** (16 chunks x 2 maps, 1200 ticks
every tick, 0 Python ticks; these chunks do not fire the Chinook, the zoo does). Strict every-tick 1800-tick zoo diffs:
`heli_chinook`, `heli`, `heli_pursuit`, `air_sale`, `air_target`, `cobra` all native, no divergence. Gate
`tests/fast tests/conformance tests/ci -m "not slow"`: **1,582 passed, 37 skipped, 21 xfailed, 0 failed**
(conformance goldens untouched); `tests/decision/test_native_guard.py` 8 passed. Not run here: the full 71-zoo list,
`tools/diff_streams.py`, the board digests and a speed comparison (the only hot-path change is one `has_disabled` test
per fire).

**Exactness traps.**

- The reference stores `sorted(set)`: the C++ side sorts and deduplicates (a `ToEnable` index also in `ToDisable` ends
  disabled in both).
- `fire` takes the disabled set once before the root-task loop; the Chinook's crates flip the set only when collected,
  never inside the fire.
- A crate's sub-task context is its *owner* (the aircraft) and its weapon slot; after a sale the owner is gone and the
  task does nothing (no "gone tower" fallback, unlike projectiles).

### 9.17 sim-cobra: every Cobra tier native (2026-10-22, branch `sim-cobra`)

Plan: `docs/simulator/NATIVE_GAPS_2026-10-22.md` §4.2 (C8-6), on main after `sim-lives-native` (§9.15). **ABI 17 -> 18**
(new node codes and node fields; no state-tuple change). FMA check clean. **Cobra 5 -> 91 / 91**: every loadout tier
except the Heli x/4 (§9.16) now compiles.

**What runs natively** (reference `engine/tasks/special.py:368-467`, `engine/spawning.py:290-326`):

| task (code) | C++ | effect read by |
|---|---|---|
| `BloonAdjustment` (47) | `fs_tasks.cpp do_bloon_adjustment`: `flags["bloon_adjustment"] += 1` | `fs_round.cpp tick_wave`: the opponent's natural spawns sum the other field's flags (`adjustment_count`) and run `apply_bloon_adjustments` (`counter % 5`, MINSTD seeded `(spawn_counter + round_seed) & 0xFFFFFFFF`, `k // 5 + 1` draws, `state % 3`: camo / regrow (not Red) / `RANK_UP`); sent waves are not adjusted |
| `BoostReducer` (48) | `do_boost_reducer`: Tower / Bloon -> `flags["boost_reducer"][cat] = f32(Amount)`; BloonRound -> `flags["bloon_round_reducer"]`, `send_unlock_reducers += 1` once per tower | `fs_match.cpp cooldown_of` (process_profile, ActivatePower; it had `red = 0`), `fs_obs.cpp power_cooldown`, `do_send`'s unlock round; the decrement on removal was native already (`fs_subtowers.cpp`) |
| `PlayerDamage` (49) | `do_player_damage`: `a = player_damage_amount(seen, Amount, MinHealth)` (u32 compares), `seen` = `synced_lives` else the opponent's `lives`; `a > 0`: child 0 with `TCtx.lives_range_override = (a, a)` (the owner's LimitHealth lives crate through §9.15's `give_lives`) and `post(owner, "player_damage", {amount, min_health})`; else child 1 (the cash crate); the child runs through `run_task` (no DisabledTasks test) | `deliver_messages`: `apply_player_damage(1 - sender)` = `lose_lives(player_damage_amount(victim lives))`, one tick later at latency 0 |
| `TransferGame` | `static._c_report` -> the `TT_AIR_REPORT` node (RedeployTower's): `report_unimplemented("TransferGame")` | the x/4 Misdirection ability |

Python: `static.py` compilers `_c_bloon_adjustment` / `_c_boost_reducer` (`br_kind` = `special._BOOST_FLAGS`,
`br_amount`) / `_c_player_damage` (`pd_amount`, `pd_min_health` & 0xFFFFFFFF) / `_c_report`; their `WAVE2_TASK_TYPES`
entries removed; `NATIVE_TOWER_FLAGS` += `bloon_adjustment`, `boost_reducer`, `bloon_round_reducer`
(`bridge._cobra_flags_reason`: int / dict of "Tower" | "Bloon" -> float / bool). `bridge._NET_KINDS` += `player_damage`
(payload exactly `{"amount": int, "min_health": int}`). The flags need no `fs_io.cpp` change (the deep `Val`
conversion keeps int / dict / bool), `synced_opponent_lives` was already Player tuple slot 16, the message payload is a
generic `Dict`. Internal `Tower::flag_boost_reducer` / `flag_bloon_adjustment` (set by the import and the two
handlers, like `flag_spotter`) let `cooldown_of` (per tracker per tick) and `adjustment_count` (per natural spawn)
skip a tower without the key.

**Shadow fork guard** (`fullsim.cpp shadow_guards`, new refusal code `COBRA`): an attacker whose trees hold one of the
three tasks is refused, because its frozen field would never fire them (the x/2 takes 2 defender lives every 15 s in
the two-field fork, a 2/x or 3/x+ fires its flag at its first TOWERS phase). The defender's own Cobra is fine (its
field is stepped; the attacker is kept above 10^8 lives, so `seen` gives the same `a`).

**Zoo `cobra`** (`tests/fast/zoos.py`): `CobraMonkey@3/2`, `@2/4`, `@4/1`, `NinjaMonkey@3/2`, `@2/3`, `SuperMonkey@3/2`,
`layout="cluster"` (one each per field: Tower Boost 30 -> 20 = 5 + 5, Bloon Boost 30 -> 20 = 10,
`send_unlock_reducers` 1), round 21, park, new state-only prelude `no_sends` (no queued sends) and new zoo entry
`abilities=("CobraMonkey@950", "CobraMonkey@1200")` (UseAbility by both players: the Misdirection starts on cooldown, so
`begin_abilities` cannot wind it up; accepted for player 0 at +950 and player 1 at +1200, the other attempt of each is
`ability_not_ready`). Not round 25 with the queued sends as planned: the first LimitHealth crate pulls the zoo's 10^6 lives to
150 (`n = 150 - lives`), and then the sends' MOABs and the camo / regrow greens the opponent's 2/x Cobras make leak:
both players dead at tick 958-1182 in every round-25 layout tried. Round 21 with Ninja camo detection: no leak, lives
10^6 -> 150 -> 146 after two hits each. `tools/diff_engines.py --zoo cobra --strict --every 1 --ticks 1800`: all 1800
ticks native, **no divergence**.

**Tests** (`tests/fast/test_tasks_native.py`, all digest-equal every tick, 0 Python ticks):
`test_cobra_bloon_adjustment_native` (six adjusters per field, count 6: both draw branches; camo, regrow and rank-ups
all seen through a spy on the reference), `test_cobra_boost_reducer_tower_cooldown` (3/1 + 4/0: the tracker stops at
20.0 s, ActivatePower at 21 s accepted), `test_cobra_bloon_round_reducer_and_sale` (a next-round send accepted with
the 4/1, `send_locked` after its sale, reducers 1 -> 0), `test_cobra_player_damage_native[plain]` (140 lives, the
synced path: both crates +2 at fire tick T, both victims -2 at T + 1), `[min_health]` (lives 2 / 1, the `None` path:
player 0 loses 1 = 2 - MinHealth, player 1 is not damaged and player 0's Cobra drops its 50-cash crate),
`test_cobra_bloon_boost_reducer_and_misdirection` (two x/3: Bloon Boost 30 -> 10; three UseAbility: one
`UNIMPLEMENTED TransferGame`), `test_cobra_zoo` (900 ticks every 5) and the slow `test_cobra_zoo_every_tick` (1800
ticks: reducers [1, 1], lives [146, 146], both cooldowns 20 s, the report).

**Rewired "refused example" tests** (no loadout tier but the Heli x/4 is refused now): `tests/fast/helpers.refuse_tiers`
wraps `static.ensure_spec` with a synthetic `SpecUnsupported("task:SyntheticRefusal")` for the Cobra tiers at a given
depth (`test_native_gating`, `test_full_tick`, `test_powers_native` Mega Boost pass, `test_sweep_native` precheck);
`helpers.private_gd()` gives the precheck / Mega Boost cases a fresh GameData, because fs_actions.cpp's precheck
reuses a spec an earlier test compiled into the shared `Data` and never asks Python. `test_pool` keeps its env
override; `test_scan_cache.NOT_NATIVE` loses the Cobra; `tests/decision/test_native_guard` (Cobra 1/0 -> 2/0 and 3/0 ->
4/0 are `upgrade_native`).

**Verification.** `tools/sweep_towers.py --towers CobraMonkey --write-verdicts`: **91 / 91 `eq`** (16 chunks x 2 maps,
0 Python ticks); `sweep_verdicts.json` moves the Cobra's 86 `task:BloonAdjustment / BoostReducer / PlayerDamage`
orders to `ok`, nothing else. All 70 named zoos (`--list-zoos`: the 69 + `cobra`) `--strict --every 1 --ticks 1800`:
equal, every tick native; **`group1` is native now** (Bloonchipper / BombTower / CobraMonkey at 4 tiers: it stopped at
tick 0 on `task:BoostReducer` before) and runs to its match end at tick 1169. `tools/diff_streams.py --preset fast`
8 / 8 and `--preset slow` 30 / 30 equal, **100 % native**, `--update-allowlist`: `known_fallbacks.json` drops all 8
entries (`spec: CobraMonkey(*): task:{BloonAdjustment, BoostReducer, PlayerDamage}`, the four `tower_state: tower flags
[...]` combinations, and `action: UpgradeTower (the upgraded spec ...)`, whose only cause in the streams was the Cobra);
the random the_rift seed-5 stream equal and fully native. Board digests unchanged (fresh cache
`scratch/bench_cache_sim-cobra`): park / mine / interchange r30 `a26dc0b7b4e25879` / `487d7d1cfa79b59a` /
`e8fb3f5f095591dc`, dense `da425c7344df6b67`, zoo `1fba55a1e67cf784` (= §10.21); r20 `4ea50972630b6600` /
`51790626ce0477ed` / `eaa85d6881602e7c`, equal to main's build on the same snapshots (§10.21's r20 values come from
another snapshot set). Speed, plain builds alternating with main's ABI-17 build (4 x 3 windows, thread CPU, r20):
x0.990 / 0.993 / 0.998 (park / mine / interchange; ~0.03-0.07 µs per tick: the reducer scan per tracker per tick, after
the per-tower bools); r30 single window 57.1k / 60.8k / 58.7k (§10.21: 55.1k / 60.5k / 58.0k). `tests/conformance`
goldens untouched. Gate on the merged branch (main with `sim-lives-native`, ABI 18): `tests/fast tests/conformance
tests/ci tests/decision tests/live -m "not slow"` **2,103 passed, 37 skipped, 21 xfailed, 0 failed**; slow
`tests/fast/test_tasks_native.py -m slow` 42 passed (the zoo test once more after its ability offsets moved from +905,
where the Misdirection is still `ability_not_ready`, to +950 / +1200); `test_sweep_native.py -m slow -k Cobra`
(`test_digest_sweep[CobraMonkey]`) passed.

**Exactness traps.**

- `player_damage_amount` compares unsigned on the low 32 bits and returns a signed 32-bit value clamped at 0; the
  victim recomputes it from its *real* lives on arrival (the owner used its synced view).
- The crate's override is `(float(a), float(a))`; `fire_collectable` f32's it at the read (§9.15).
- `apply_bloon_adjustments` runs only for natural spawns and only when the sum is non-zero; the seed is the round seed
  at the spawn (`bloon_adjustment_seed` "current"; the bridge runs default knobs only).
- `bloon_round_reducer` is once per tower (a second fire does not add a reducer); `boost_reducer` replaces the
  category's value, it does not add.
- A Cobra on the attacker's side refuses the shadow fork (`COBRA`): the forks of such a base run two-field.

## 10. Benchmarks and baseline 2026-10-17


The training-shaped benchmark set the Phase C porters measure against (`tools/bench/`, `tools/bench_sim.py suite`),
and the baseline recorded on `semantics-v1`. Compare C++ work against these numbers, not against section 2: the
engine became slower with the 2026-10-17 trace fixes. For example, `dense` on the Python engine went from 740 ticks/s
(2026-10-14) to 434 ticks/s.

### 10.1 What the suite runs

It models what training runs: two scripted `meta` players (loadout Bloonchipper, Banana Farm, Monkey Apprentice,
Boosts Only powers) in mid and late game, with many towers and bloons and the powers in use.

**Engines.**
- `py`: `Match`, `core="py"`. The suite runs it in a child process started with `BLOONSIM_CORE=py`, so `f32` and
  `row_of` are the pure-Python versions too.
- `cpp`: `Match`, `core="cpp"` (the `_ccore` hot loops).
- `cpp_full`: the full-tick engine. It uses `Rollout` for stepping without players, clone, fork rollouts and rushes,
  and `Match(core="cpp_full")` with `drive` for stepping with players.

Each `cpp_full` row records `python_ticks` (the ticks that fell back to the Python engine) and the
`bridge.check_supported` reason. In the tables, `(all py)` means every tick fell back and `(native)` means none did.
Each row also stores the end-of-window `state_digest`, and the report checks that the three engines agree.

**Scenarios.**
- `meta_vs_meta`: snapshots of meta vs meta at seed 13, players deciding every 6 ticks (as in the goldens), taken at
  the first tick of rounds 5, 12, 20 and 30 on park, hydro_dam, mine, interchange, swamp and the_rift. Four phases
  per snapshot:
  - `step`: 1,800 ticks without players;
  - `players`: 1,800 ticks with both scripted players restored from the snapshot;
  - `clone`: `clone_state`, or `Rollout.clone` for `cpp_full`;
  - `rollout`: fork, then 600 ticks without players. The fork cost is included.
  Not every snapshot exists: swamp ends in round 19 and hydro_dam in round 25 (`winner=0 reason=lives`), so 21 of
  the 24 snapshots are measured.
- `rush`: 1,800 ticks without players against the meta boards of the round-13 and round-22 snapshots. Both players
  get +$25,000 and a ready Bloon Boost, then submit:
  - round 13: Bloon Boost and 5 × ZebraGroup1 regrow (the all-out);
  - round 22: Bloon Boost, BFBGroup1, ZOMGSpaced1, BFBSpaced1 and 2 × MOABGroup1.
  All 12 actions were accepted on every map.
- `dense`: as section 2. The park meta towers at the end of round 15, natural round 28, 5 sends queued per field.
- `zoo`: as section 8. Dart, Tack and Super at tier 2, two of each per field, park round 25, 5 sends queued.
- `idle`: as section 8. No towers, park round 28, 5 sends queued and Bloon Boost on both fields.
- `zoo` under `cpp_full_stale` (with `--stale-native-towers`): the zoo with `bridge.NATIVE_TOWERS` forced on. This
  runs the stage-2a tower code, which predates the trace fixes. It is **not exact**: its digest differs from py.
  It shows only where stage 2a stood.

**Peaks.** Peak counts (alive bloons / live projectiles / towers, both fields) are sampled every 30 ticks inside the
window. The sampling time is excluded from the timing.

**Snapshot cache.** The snapshots are cached as pickles in `scratch/bench_cache/` (git-ignored). The key is:
- the GameData fingerprint;
- the strategy name and a hash of the strategy JSON plus the opening book;
- the map, the seed and the round.

A round the match never reaches is cached as an "unreached" marker. Generating all 6 maps once takes about 3 min
(C++ hot loops, which are digest-identical to py).

**Restoring the players.** The scripted players are saved as their attribute dicts without the members derived from
GameData. To restore them, the suite builds a fresh `ScriptedPlayer`, calls `reset(match.info(i))`, then writes the
saved attributes back. `tests/bench/test_bench_smoke.py` checks that a restored continuation is digest-identical to
the live match.

### 10.2 Commands (baseline run)

Run from any directory: `R` is the main checkout and `WT` the worktree. The baseline numbers are for engine commit
`3d0a719` (`semantics-v1`). Machine: Apple Silicon arm64 (16 cores), macOS 26.5, Python 3.14.6, numpy 2.5.3, the same
machine as section 2.

```
python3 -I "$R/tools/venv_run.py" "$WT" tools/build_core.py
python3 -I "$R/tools/venv_run.py" "$WT" tools/bench_sim.py suite --phases --stale-native-towers \
    --json scratch/bench_cache/suite_full.json --md scratch/bench_cache/suite_full.md      # 398 s
python3 -I "$R/tools/venv_run.py" "$WT" tools/bench_sim.py snapprofile --core py --map park --round 20 --top 20
python3 -I "$R/tools/venv_run.py" "$WT" tools/bench_sim.py cbreak --ticks 6000
python3 -I "$R/tools/venv_run.py" "$WT" -m pytest -q tests/bench -m "slow or not slow"
```

Options:
- `suite --maps a,b --snap-rounds 5,12 --kinds meta,rush,fields --ticks N ...` narrows the run.
- `training --engines cpp_full --json part.json` runs one engine group in one process.
- The JSON keeps every row, including the per-map phase timers and the digests.

**Stale cache.** The snapshots in the main checkout's `scratch/bench_cache/` predate the powers port (package 8) and
must be regenerated before they are used again; §10.9 and §10.11 were measured with a fresh cache. Either delete the
directory or pass a new one:
`python3 -I "$R/tools/venv_run.py" "$WT" tools/bench_sim.py suite --cache-dir scratch/bench_cache_new --json
scratch/bench_cache_new/suite.json --md scratch/bench_cache_new/suite.md` (generating the snapshots of all six maps
takes about 3 min).

### 10.3 Baseline: meta vs meta

Medians over the maps that reach the round, in ticks/s (clone in ms). The `cpp_full` value matches `cpp` in every
cell, because all ticks fall back (`NATIVE_TOWERS = False`, so every state with a tower runs the Python tick).

| Round | Snapshot towers | Peak bloons (step window) | step py | step cpp | players py | players cpp | rollout py | rollout cpp | clone ms |
|---|---|---|---|---|---|---|---|---|---|
| 5 | 6 | 31–100 | 1,389 | 3,046 | 882 | 2,075 | 1,093 | 2,726 | 0.27 |
| 12 | 10–11 | 33–46 | 1,001 | 2,052 | 882 | 1,709 | 957 | 1,976 | 0.34 |
| 20 | 12 | 90–128 | 575 | 1,307 | 547 | 1,152 | 774 | 1,435 | 0.34 |
| 30 | 18–24 | 222–359 | 302 | 814 | 298 | 739 | 365 | 880 | 0.39 |

Step without players, per snapshot (ticks/s; peaks are bloons / projectiles / towers):

| Map | Round | Peaks | py | cpp | cpp_full |
|---|---|---|---|---|---|
| hydro_dam | 5 | 58 / 8 / 6 | 1,405 | 3,030 | 3,030 (all py) |
| interchange | 5 | 62 / 6 / 6 | 1,337 | 3,072 | 3,085 (all py) |
| mine | 5 | 78 / 6 / 6 | 1,372 | 2,815 | 2,846 (all py) |
| park | 5 | 100 / 7 / 6 | 1,209 | 2,880 | 2,930 (all py) |
| swamp | 5 | 31 / 6 / 6 | 1,471 | 3,062 | 3,077 (all py) |
| the_rift | 5 | 65 / 6 / 6 | 1,458 | 3,168 | 3,151 (all py) |
| hydro_dam | 12 | 43 / 19 / 11 | 931 | 1,861 | 1,866 (all py) |
| interchange | 12 | 46 / 10 / 10 | 1,054 | 2,300 | 2,287 (all py) |
| mine | 12 | 44 / 13 / 10 | 1,044 | 2,020 | 2,019 (all py) |
| park | 12 | 33 / 10 / 10 | 1,017 | 2,153 | 2,216 (all py) |
| swamp | 12 | 42 / 14 / 10 | 872 | 2,004 | 1,989 (all py) |
| the_rift | 12 | 43 / 10 / 10 | 985 | 2,084 | 2,078 (all py) |
| hydro_dam | 20 | 128 / 27 / 12 | 575 | 1,268 | 1,263 (all py) |
| interchange | 20 | 108 / 13 / 12 | 541 | 1,357 | 1,342 (all py) |
| mine | 20 | 109 / 20 / 12 | 622 | 1,312 | 1,301 (all py) |
| park | 20 | 90 / 22 / 12 | 582 | 1,307 | 1,309 (all py) |
| the_rift | 20 | 112 / 14 / 12 | 545 | 1,298 | 1,222 (all py) |
| interchange | 30 | 222 / 22 / 21 | 296 | 822 | 822 (all py) |
| mine | 30 | 319 / 34 / 24 | 310 | 746 | 744 (all py) |
| park | 30 | 359 / 17 / 18 | 273 | 814 | 806 (all py) |
| the_rift | 30 | 227 / 15 / 21 | 308 | 814 | 808 (all py) |

The scripted players cost about 5% at round 20 and 1–2% at round 30 on the Python engine (the `players` phase
against `step`). On `cpp` they cost 10–30%. Bot time is not engine time: once the engine is native, a training loop
pays for its own players separately.

### 10.4 Baseline: rushes and fields

| Scenario | Map(s) | Peaks (bloons / proj. / towers) | py | cpp | cpp_full |
|---|---|---|---|---|---|
| rush r13: boosted regrow zebras ×5 per side | 6 maps | 75–167 / 7–20 / 10–12 | 493–608 | 1,058–1,387 | same as cpp (all py) |
| rush r22: BFB + ZOMG + MOAB, boosted | 5 maps (not swamp) | 229–359 / 15–18 / 14 | 354–402 | 886–1,088 | same as cpp (all py) |
| dense (park r28, 12 towers) | park | 241 / 8 / 12 | 434 | 1,261 | 1,255 (all py) |
| zoo (Dart / Tack / Super t2, r25) | park | 288 / 27 / 12 | 728 | 2,149 | 2,173 (all py); stale stage 2a forced: 35,084 (native, digest ≠ py) |
| idle (no towers, r28, Bloon Boost) | park | 56 / 0 / 0 | 8,168 | 31,100 | 703,789 (native) |

Clone, in ms (`clone_state` for py and cpp; `Rollout.clone` for cpp_full):
- dense: 0.30;
- zoo: 0.26, or 0.015 for the forced stage-2a C++ copy;
- idle: 0.17 on py and cpp, 0.014 for the C++ copy.

**Digest check:** 77 windows were compared across py, cpp and cpp_full, with 0 mismatches.

### 10.5 Where the Python engine spends its time

Per-phase µs/tick, from the `--phases` pass of the no-player window: the mean over the maps that reach the round,
timed by phase overrides. "Rest" is every other phase together: `clean_targets` (5–13), `round_spawning` (6–21),
`profile` (4–6) and the remaining ~20 phases (≤ 9 µs/tick together).

| Window | TOWERS | BLOONS | TASKS | Rest | Wall µs/tick | Towers share |
|---|---|---|---|---|---|---|
| meta round 5 | 456 | 188 | 61 | 24 | 734 | 62% |
| meta round 12 | 697 | 185 | 111 | 23 | 1,021 | 68% |
| meta round 20 | 1,159 | 295 | 263 | 30 | 1,753 | 66% |
| meta round 30 | 2,301 | 559 | 485 | 36 | 3,388 | 68% |
| dense | 1,689 | 404 | 215 | 29 | 2,343 | 72% |
| zoo | 651 | 245 | 428 | 48 | 1,378 | 47% |

The same windows with the `cpp` hot loops: round 20 at 523 / 132 / 87 µs/tick (wall 770) and round 30 at
773 / 259 / 194 µs/tick (wall 1,258).

**cProfile, cumulative top 20.** Python engine (`BLOONSIM_CORE=py`) on the park round-20 snapshot, 1,800 ticks
without players: 6.74 s under the profiler (267 ticks/s; 575 ticks/s without it), 19.8M function calls. The field
has 12 towers, which means 40 weapon slots ticked per tick across both fields (72,000 `process_weapon` calls).

| Function | Calls | Cumulative s | Share |
|---|---|---|---|
| `match.Match.step` → `_step_one` → `_run_phase` | 1 / 1,800 / 39,600 | 6.75 | 100% |
| `towers.process_towers` | 3,600 | 4.40 | 65% |
| `towers.process_tower` | 21,600 | 4.37 | 65% |
| `weapons.process_weapon` → `_process_weapon` | 72,000 | 4.19 / 4.16 | 62% |
| `weapons.find_weapon_target` | 72,000 | 3.42 | 51% |
| `targeting.select_target` | 64,800 | 2.84 | 42% |
| `tasks.process_live_tasks` | 3,600 | 1.23 | 18% |
| `projectiles.process_projectile` | 16,023 | 1.14 | 17% |
| `targeting.rows_in_range` | 66,090 | 1.03 | 15% |
| `bloons.process_bloons` | 3,600 | 0.96 | 14% |
| `targeting.scan_distance_grid` | 34,898 | 0.92 | 14% |
| `projectiles._collide` | 16,023 | 0.76 | 11% |
| `targeting._eligible` | 65,370 | 0.63 | 9% |
| `targeting.grid_window` | 34,898 | 0.62 | 9% |
| `targeting.edge` | 139,592 | 0.52 | 8% |
| `status.untouchable_mask` | 68,949 | 0.51 | 8% |
| `f32.f32` | 1,125,384 | 0.47 | 7% |

By own time (tottime), the top entries are:
- `dict.get`: 3.85M calls, 0.36 s;
- `targeting.edge`, `rows_in_range` and `scan_distance_grid`: about 0.32–0.35 s each;
- `f32`: 1.1M calls, 0.26 s, plus 0.2 s of `struct` pack/unpack;
- the `untouchable_mask` generator: 1.16M calls, 0.25 s.

Target selection (`find_weapon_target`, every weapon slot every tick) is half of the engine on a meta board. The
next largest costs are projectiles (collision included) and the bloon phase.

### 10.6 The C++ full-tick engine: wall-clock breakdown

`bloonsim._cfull` exposes no per-phase timers (no timing API in `fullsim.cpp`), and phase overrides disable the
native path. So `bench_sim.py cbreak` times the bridge calls from Python. Each field ran 6,000 ticks:

| | idle (native) | zoo (exact) | zoo, stage 2a forced (not exact) |
|---|---|---|---|
| `check_supported` | 0.005 ms | refused: "towers/tasks run on Python" | 0.018 ms |
| import (`to_sim`, static tables warm) | 0.019 ms | – | 0.036 ms |
| `Sim.step` | 1.28 µs/tick (779k ticks/s) | – | 22.6 µs/tick (44k ticks/s) |
| `Sim.clone` | 0.029 ms | – | 0.14 ms |
| export (`export_into`) | 0.51 ms | – | 2.5 ms |
| `state_digest` of the exported state | 3.1 ms | – | 14.5 ms |
| `Match(core="cpp_full")`, no digests | 764k ticks/s | – | 44k ticks/s |
| `Match(core="cpp_full")`, `digest_every=60` | 34k ticks/s | – | 7.3k ticks/s |

A digest every 60 ticks costs about 50–240 µs/tick, which is far more than the tick itself. Training must digest
only a sample (C6), never on a fixed short period.

### 10.7 Targets for the porters

A match is about 45k–100k ticks: the meta snapshots reach round 30 at tick ~40k, and a match that goes into the 40s
reaches ~100k. One million matches at ~70k ticks is 7×10^10 ticks.

| Engine speed (both fields) | µs/tick budget | Matches / core / day (45k-tick match) | Matches / core / day (100k-tick match) | Core-days per 1M matches (70k ticks) |
|---|---|---|---|---|
| measured py, meta round 20 (575) | 1,740 | 1,100 | 500 | 1,410 |
| measured py, meta round 30 (302) | 3,310 | 580 | 260 | 2,680 |
| measured cpp hot loops, round 20 (1,307) | 765 | 2,500 | 1,130 | 620 |
| 10k ticks/s | 100 | 19,200 | 8,640 | 81 |
| 50k ticks/s | 20 | 96,000 | 43,200 | 16 |
| **100k ticks/s (C4)** | **10** | **192,000** | **86,400** | **8.1** |
| 300k ticks/s | 3.3 | 576,000 | 259,200 | 2.7 |

At 100k ticks/s on 16 cores, one million matches take about half a day.

**Per-tick budget at 100k ticks/s: 10 µs for both fields.** Split by today's Python phase shares on a meta board
(round 20 to 30), it is:

| Part | Python today (round 20 / round 30) | Budget at 100k ticks/s | Per object |
|---|---|---|---|
| TOWERS (target selection + weapon state machine) | 1,159 / 2,301 µs | ~6.6 µs | 40 weapon slots at round 20: **~165 ns per weapon slot per tick** |
| BLOONS (statuses, move, pops, grid) | 295 / 559 µs | ~1.7 µs | 100–360 bloons: **~5–17 ns per bloon per tick** |
| TASKS (projectiles, collision, timers) | 263 / 485 µs | ~1.5 µs | 15–35 projectiles: **~50–100 ns per projectile per tick** |
| everything else (≈ 20 phases) | 30 / 36 µs | ~0.2 µs | |

The gap to close is ~175× at round 20 and ~330× at round 30 against the Python reference (~75× / ~120× against the
`cpp` hot loops). The C4 "done when" (100k ticks/s on a busy field with meta loadouts) corresponds to the
`meta_vs_meta` `step` rows at rounds 20 and 30, and the `rush` r22 rows, under `cpp_full` with `(native)`.

### 10.8 What could not be measured (2026-10-17)

- **Native `cpp_full` on any field with towers.** `NATIVE_TOWERS = False`, so every `meta_vs_meta`, `rush`, `dense`
  and `zoo` window falls back to Python on every tick (`python_ticks == ticks`). The `cpp_full` columns are the `cpp`
  hot loops plus a per-tick `check_supported` that returns at the first tower; no overhead is visible.
- **The meta loadout towers are not in the stage-2a spec set.** Bloonchipper, Banana Farm and Monkey Apprentice are
  missing, so even forcing `NATIVE_TOWERS` would not run the meta boards natively. The only native tower number is
  the forced stage-2a zoo (Dart / Tack / Super): 35k–44k ticks/s, with a digest that differs from py.
- **Per-phase timing of the C++ engine.** There is no timing API in `_cfull`, and phase overrides force the Python
  path (section 10.6 gives the bridge breakdown instead).
- **Late snapshots on two maps.** swamp (rounds 20 and 30, and its round-22 rush) and hydro_dam (round 30) are never
  reached, because the meta mirror ends by lives first.
- **Peak counts** are 30-tick samples and can miss shorter spikes.

### 10.9 C4a: hot-loop breakdown before / after (2026-10-18, branch `cpp-perf`)

C4a makes the native full tick faster without changing a single result: every change keeps the reference's float32
operations in their order (no FMA, `-ffp-contract=off`), its tie rules and its container orders. The gates after
every step: the zoos strict every-tick equal (`tools/diff_engines.py --strict --every 1 --ticks 1800`; at the end
53: the 28 of wave 2, groups 0 / 5 / 7, idle, tasks_timers, tasks_chain, tasks_weapons, tasks_spawn, ice, ice_viral,
ice_shards, glue_rs, sub_rs, phoenix, supply_drop, carrier, air_sale and power_meta / track / bloon / mega / instant /
live / eco / sabotage), `tests/fast` + `tests/conformance` + `tests/ci -m "not slow"` (291 + 1205 passed, 23
xfailed at the end), the slow native sweeps (77 passed, before the merges), and `tools/diff_streams.py --preset fast`
(every stream equal, exit 0). No Python engine change, no golden change. ABI 17 (internal state only: the export is
unchanged).

**Throughput, final (every package merged: main 6e34d7f against cpp-perf; ticks/s, both fields, one core, Apple
M-series, `bench_sim.py training --engines cpp_full --kinds meta,fields --cache-dir <fresh>`, step without
players).** "Before" is main 6e34d7f built and run on the same machine with the same fresh snapshot cache minutes
earlier; every board below is native on both sides.

| board | before (main 6e34d7f) | after (cpp-perf) | × |
|---|---|---|---|
| meta r5 (6 maps) | 131k–205k (median 178k) | 245k–415k (median 323k) | 1.8–2.0 |
| meta r12 (6 maps) | 117k–140k | 229k–274k | 1.8–2.1 |
| meta r20 hydro_dam / interchange / mine / park / the_rift | 56.9k / 53.0k / 62.2k / 62.9k / 51.2k | **103.6k / 95.5k / 102.3k / 109.2k / 93.9k** | 1.6–1.8 |
| meta r30 interchange / mine / park / the_rift (18–24 towers, up to 330 bloons) | 19.9k / 20.6k / 16.4k / 19.8k | **37.6k / 41.1k / 34.6k / 40.9k** | 1.9–2.1 |
| dense (round 28) | 27.4k | **60.1k** | 2.2 |
| zoo (round 25, 12 towers, 213 bloons) | 33.8k | **82.4k** | 2.4 |
| idle | 708k | **1.05M** | 1.5 |
| fork + rollout, meta r20 (5 maps) | 81k–106k | 137k–175k | 1.6–1.8 |
| fork + rollout, meta r30 interchange / mine / park / the_rift | 26.2k / 43.8k / 28.8k / 26.5k | 47.2k / 74.9k / 54.7k / 51.8k | 1.7–2.0 |
| both scripted players every 6 ticks, median | 2,735 | 2,873 | (the players' Python dominates) |
| `Rollout.clone` (median) | 25 µs | 12 µs | 2.1 |
| `cbreak` zoo / idle, 6,000 ticks (after the package 3 / Ice merge) | – | 93k / 1.18M | |

swamp r20 / r30 and hydro_dam r30 are never reached (the meta mirror ends by lives). Earlier, before the merges (ABI
11, the pre-package-3 engine), the same work measured: zoo 34k (main a21011e) → 61k (C4a part 1, c8480e9) → 82k; meta
r5 134k–199k → 253k–420k; r12 113k–138k → 237k–273k; idle 679k → 1.00M.

**Late boards (the real targets now that rounds 20–30 and `dense` run natively).** Profile build, µs per tick:

| | meta park r30 | meta mine r30 | dense |
|---|---|---|---|
| tick (profile build) | 36.4 | 33.0 | 21.8 |
| BLOONS (grid / move / pops / compaction / statuses) | 11.3 (3.2 / 2.2 / 1.8 / 1.4 / 0.8) | 9.4 (2.1 / 1.5 / 1.9 / 1.2 / 1.0) | 7.0 (2.0 / 1.6 / 0.6 / 0.6 / 0.7) |
| TOWERS (weapon slots; First / Last scan) | 17.4 (54; 9.8) | 16.4 (68; 7.2) | 11.6 (36; 6.6) |
| per scan: cells / rows / eligibility tests | 15 / 29 / 19 | 8 / 19 / 15 | 16 / 23 / 14 |
| TASKS (collision) | 6.9 (2.2) | 6.3 (2.5) | 2.6 (0.6) |
| operator new per tick | 68 | 78 | 31 |

TOWERS is half of a late tick: ~200 ns per First / Last scan, most of it the eligibility tests of rows that sit in a
visited cell but fail the range or camo test (~19 per scan at park r30), then ~55 ns of state machine per slot.
BLOONS grows with the bloon count (grid ~10 ns, move ~7 ns, compaction ~4 ns per bloon), and the pops of 330-bloon
fields allocate (the children's hit rings / ancestors / histories are state). The 100k target on a round-30 board
needs another ~3×: the next steps are a cheaper eligibility walk (per-cell addon bounds, rows of a cell fully inside
the range skip the range test), compaction folded into the grid build, and pooled row vectors for the children.

**Per-kernel profile, zoo (before the merges: c8480e9 against d175e85; 1,800 ticks, `build_core.py --only full
--profile`, µs per tick, both fields).** The
timers cost about 20 ns per scope (the profile build runs the zoo at 15.4 µs/tick against 12.3 µs plain), so the
small per-call numbers carry that overhead.

| phase / kernel | c8480e9 | final | per call c8480e9 → final | what changed |
|---|---|---|---|---|
| tick | 18.8 | 15.4 | | |
| BLOONS | 6.79 | 6.32 | | |
| &nbsp;&nbsp;build_grid | 2.30 | 2.27 | 1,147 → 1,133 ns | (C4a part 1: counting sort, cell table, row keys) |
| &nbsp;&nbsp;bloon move | 2.04 | 2.00 | 1,024 → 1,005 ns | (part 1: route buckets) |
| &nbsp;&nbsp;pops / leaks / regrows | 0.97 | 0.50 | 862 → 446 ns, 17.1 → 3.2 allocations | children ids, levels, survivors, new rows in scratch buffers; the parent's ring / history read in place; one column resize per appended batch |
| &nbsp;&nbsp;bloon compaction | 0.60 | 0.60 | | (tried memmove runs: slower with the many short runs a pop leaves; kept row by row) |
| TOWERS | 7.80 | 5.84 | | |
| &nbsp;&nbsp;process_weapon | 7.32 | 5.35 | 458 → 335 ns | the per-tick aim kept unevaluated (below); in-place flag writes |
| &nbsp;&nbsp;find_weapon_target | 5.37 | 4.14 | 336 → 259 ns | |
| &nbsp;&nbsp;First / Last scan | 3.61 | 2.40 | 301 → 200 ns; cells 236 → 187, rows 327 → 223, eligibility tests 161 → 86 per tick | non-empty cells only (cell jumping), range-circle pruning |
| &nbsp;&nbsp;fire | 1.10 | 0.38 | 1,480 → 516 ns | the spawned task built in place, no private dict |
| TASKS | 3.09 | 2.50 | | |
| &nbsp;&nbsp;projectile collide | 1.97 | 1.51 | 182 → 140 ns | candidates, masks, circle and line test in one pass |
| &nbsp;&nbsp;spawn_projectile | 0.80 | 0.11 | 488 → 68 ns, 9.9 → 1.7 allocations | lazy private dict, in-place construction |
| CLEAN_TARGETS | 0.50 | 0.19 | 252 → 96 ns | dead tasks removed by shifting the shorter side |
| operator new per tick | 44.1 | 20.6 | | |

The same build on `z:air_target` (32 towers, 177 Target projectiles): 25.1k → 30.9k ticks/s plain; TASKS is
there 42 µs/tick of which the Target movement is ~113 ns per projectile (three atan2, a cos / sin and a sqrt per
tick, all needed for the exact heading) and AIRCRAFT ~16 µs (left alone: the aircraft code is being reworked on
`cpp-air2`).

**What changed, per kernel (since c8480e9; part 1 is listed at the end).**

- *Projectile private dict (`Projectile::lazy_priv`).* A native spawn stores none of the keys `spawn_projectile`
  builds (radius, collision, on_hit, on_term, dmg_type, dmg_types, only_target, ignore_status, filter,
  underground_ok, lifetime, terminate_on_zero, remove_on_round_end, grows_on_round_end, term_tasks_only_at_zero,
  terminate_on_tower_removed, only_past_cutoff, weapon_slot, the RBE keys, mv): they are the TaskNode's constants and
  typed mirrors that never change after the spawn (rbe_cur is mirrored in `mv.rbe_cur`), so `proj_priv_to_py`
  rebuilds them in the spawn's order. `priv` keeps only the keys added after "mv" (hid, payload_fired, wpos,
  weapon_detached, gone_tower) in insertion order; "wpos" is a placeholder there, valued (wx, wy) on export. The two
  readers of a spawn-built key go through the mirror (`proj_term_on_tower_removed`, rbe_cur). An imported projectile
  keeps its whole dict.
- *Spawn in place.* The Task is constructed at the end of the live deque `add_live_task` would use, so a spawn moves
  no 1 KB Task; a ReturnToSender projectile (whose StartOnTarget collision runs sub-tasks that must be appended
  before it) is still built aside and appended last. A native MotionCurve keeps its curves as numbers only, the
  Python tuples are built on export.
- *Collision.* One pass over the candidate cells does the masks, the circle test and, when the circle misses, the
  CircleToLine sweep test; each is a pure test of the row, so the hits are the reference's in its order.
- *Grid scans.* A window column's cells are consecutive keys, so their rows are one range of the grid: the scan jumps
  from a cell's first row to the next cell (`cell_start[key + 1]`) instead of probing every window cell; the global
  scan likewise. While no bloon moved since the build, a cell whose rectangle is farther than f32(r) + max
  |hit_addon| (1e-5 relative + 1 unit of slack; border cells extend to infinity, keys are clipped) is skipped: it
  holds no row that passes the range test, so the walk over the other cells and the pick are unchanged.
- *Weapon aim.* `WeaponState.aim_angle` is re-aimed every tick but read only by Fire and the export:
  `WeaponSt::set_aim_to` keeps the two points and `aim()` evaluates the same `atan2(x1 - x0, -(y1 - y0))` when read.
  The field is renamed (`aim_v`) so code merged later that reads it directly fails to compile.
- *Pops, CLEAN_TARGETS, scratch.* Pops lease their buffers; `flush` resizes the columns once per batch; dead tasks are
  removed by moving the live tasks after the first dead one or the live tasks before the last dead one (then popping
  the front), whichever is fewer, same survivors in the same order; scratch leases take one thread_local lookup; the
  bloon store is filtered in place; `dset_fl` / `dset_bo` overwrite a flag of the same kind in place.
- *Part 1 (c8480e9 and before):* the `FS_PROFILE` profiler, per-thread scratch buffers, the counting-sort grid with
  the per-cell start table (48+ bloons) and per-row keys, `rows_in_range` by cells, in-scan eligibility for the
  First / Last / global scans, bucketed route segments, column compaction, plain float conversions, collision ranges
  from the cell table, in-place `wpos`, no PyObject traffic per spawn, the atomic insertion stamp, the lazy Rollout
  template.

**Exactness traps (read before touching these kernels).**

- *The grid's `moved` flag.* Statuses and the ReturnToSender pull write bloon positions after the grid build. Every
  shortcut that trusts a row's cell (the cell windows of `rows_in_range`, the circle pruning of the scans, the per-row
  distance / RBE keys) must check `g.moved` and fall back to the reference walk; a missed check changes a target only
  on the rare tick where a moved bloon crosses a cell edge, so the zoos alone do not catch it.
- *Per-build row keys.* `gd2e` / `grbe` are the distance-to-end and RBE of each grid row at the build; they are valid
  only until a bloon moves (same flag) and only for the row order of that build.
- *Nested scratch leasing.* A collision can spawn and process another projectile, a spotter search runs inside a
  weapon: a lease must be a scope (`Scratch<T>`), released in LIFO order, never kept across a call that may lease the
  same type, and never resized through a stale reference after a nested lease.
- *Dict insertion order.* A lazily built dict must give the export the reference's key order: spawn-built keys
  first, then later keys in the order they were added (payload_fired before hid on a StartOnTarget spawn), wpos at
  its first write.
- *Deque order of spawned tasks.* Constructing a task in place is only exact when nothing between the slot's creation
  and the end of the spawn appends to the same deque (ReturnToSender is excluded for that reason).

**Where the zoo's time goes now (plain build, ~12.3 µs/tick at 1,800 ticks).** Roughly BLOONS 5.2 µs (grid 1.9,
move 1.7, compaction 0.5, pops 0.4), TOWERS 4.6 µs (16 weapon slots: ~150 ns of scan, ~130 ns of state machine,
flags and libm per slot), TASKS 2.0 µs (collision ~110 ns per projectile), the rest 0.4 µs. The next steps with
measured value: the grid build (counting sort over 386 cells per side per tick), the weapon slot overhead, and the
Target movement's libm calls.

### 10.10 C5: process pool and GIL (2026-10-18, branch `cpp-proc`)

**Pool API (`bloonsim/match/pool.py`).** `run_matches(jobs, workers=None, *, gd, root, mode, ruleset,
start_method="spawn", check_every=0, check_fraction=0.0, upgrades=False, setup=None, timeout=None)` plays whole
matches in worker processes on the C++ engine and returns one `MatchOutcome` per job **in job order** (winner,
reason, end tick / round, lives, actions, rejected, native `state_hash`, optional `hashes` samples, `digest` and
`checked` for Python-checked jobs, optional `action_log`, wall time, pid). A `MatchJob` is a `MatchConfig` (its
own seed, `max_round` / `max_ticks`) plus two `PlayerSpec`s (scripted strategy or a `"module:function"` factory,
decision period, reaction delay, `tower_powers`) or a recorded action stream (`actions`, replayed without players).
Helpers: `meta_jobs(n, maps, max_round, seed)` (job i: `maps[i % len]`, seed `seed + i`), `replay_job`,
`play_match` / `run_job` (one job in this process), `reference_match` (the job on `core="py"`), `preflight`,
`sample_indices`, `summary`.

- **Hard failure.** Before any worker starts, the parent checks the extension (a missing, stale-ABI or stale-source
  build) and runs `fast.training_check` once per distinct configuration (compared by equality up to seed / core, no
  `hash()`). Workers run `Rollout(require_native=True)`. Any failure raises `PoolError` in the caller with `kind`
  (`extension`, `config`, `native`, `digest`, `error`, `init`, `crash`, `timeout`, `lost`), the job `index` / `tag`,
  the `tick` and the `FallbackReason`; the other jobs are cancelled, the workers terminated, and no partial list is
  returned. A dead worker (`os._exit`, segfault) is `crash`; a worker exception keeps its traceback in `detail`.
- **Python check (C6 sampling).** `check_every=k` or `check_fraction=f` (e.g. 0.01: `ceil(n·f)` jobs spread evenly,
  index 0 first) re-runs those jobs in the worker on the Python engine (`runner.run_headless_match` with fresh
  players, or the action stream) and compares the final `state_digest`; a difference is `PoolError("digest")` with
  both digests and the end tick (`tools/diff_engines.py` finds the first divergent tick).
- **Determinism.** A job is self-contained, so outcomes do not depend on the worker count, start method or worker
  (tested inline / 1 / 2 / 3 / 16 workers, `state_hash` included). `spawn` is the default (macOS-safe); `fork`
  inherits the GameData. Each worker loads the GameData once (from disk with a fingerprint check, or unpickled once
  when the caller passes `gd`) and compiles the static tables once.
- **The match loop** (`play_match`) is `runner.drive` on a `Rollout`: before a due tick every player whose decision
  is due observes (`build_observation` on the state exported at that tick), acts and its actions are submitted; the
  C++ engine then steps to the next decision tick in one call. A Python-checked pool match is digest-equal to
  `run_headless_match(core="py")` with the same players (`tests/fast/test_pool.py`).

**Measured matches/s** (`tools/train_smoke.py --rounds 8 --replay`, meta vs meta without Tower Boost / Red Hot
Spikes, maps park / mine / hydro_dam / interchange, seeds 1.., spawn, this machine: 16 cores; each run includes
worker start-up, ~1–1.5 s):

| workers | matches | players: matches/s | players: ticks/s | s per match (in worker) | replay: matches/s | replay: ticks/s |
|---|---|---|---|---|---|---|
| 1 | 64 | 0.73 | 7.9k | 1.37 | 9.0 | 98k |
| 4 | 64 | 2.79 | 30k | 1.41 | 31 | 341k |
| 8 | 64 / 256 | 4.48 / 4.99 | 49k / 54k | 1.71 / 1.58 | 45 / 61 | 488k / 660k |
| 12 | 256 | 5.79 | 63k | 2.01 | 69 | 755k |
| 16 | 64 / 256 | 5.43 / 6.42 | 59k / 70k | 2.59 / 2.41 | 45 / 72 | 490k / 786k |

A round-8 match is 10.9k ticks. With players, ~85 % of a match is Python: `build_observation` ~0.3 ms per player
per decision (1.07 s of a 1.45 s match), the export for the observation ~0.1 ms per decision, the scripted
`act` ~0.04 ms; the engine itself steps these early boards at ~75k–170k ticks/s (`replay` rows: 98k ticks/s per
process, players and observations removed). Scaling is near-linear to 4 workers and flattens above 8: the time per
match grows from 1.4 s to 2.4 s at 16 workers (the cores do not all run at the same speed; memory traffic), and
short runs pay the worker start-up. Training throughput is therefore bounded by the Python player side until the
observation is built natively (phase D; done in §10.12: 8–11× more matches/s).

Hard failures seen in these runs (by design): the meta players' **Tower Boost** activation (`ActivatePower
TowerPower_Boost (non-Bloon powers: package 8)`, e.g. hydro_dam seed 111 at tick 6660; hence `tower_powers=False`
for the table) and an **UpgradeTower** to a tier whose spec does not compile (hydro_dam seed 27 at tick 11880 with
`--rounds 10`; `training_check(upgrades=True)` lists `Bloonchipper(1,1,1,1,0,0): task:TimerFire` and
`MonkeyApprentice(0,0,0,0): task:ChainTasks`, package 3). Use `run_matches(upgrades=True)` to refuse such a
loadout up front.

**GIL.** `Sim.step` releases the GIL only for runs of at least 16 ticks on a field without towers, live tasks or bloon
statuses (and without OBJ values in network payloads / spawn-modifier params / stats, and no Bloon Boost message in
flight). The tick does touch Python on these paths, which keep the GIL (`fullsim.cpp` "GIL and threads"):

- due actions: `apply_pending_actions` reads `StampedAction.action` (`PyObject_GetAttrString`) for every result and
  moves owned references; `do_power` reads `action.x / .y`; TowerCommand reads its arguments; an upgrade spec not yet
  compiled calls the Python spec compiler;
- tower removal (sale, sub-tower lifetime): `make_gone_tower` imports `bloonsim.engine.status` and builds a
  `GoneTower`;
- CreateTower: `spec_for` may call the Python spec compiler;
- **every projectile spawn** copies Vals owning shared Python tuples from the static Data (`on_hit_v`, `on_term_v`,
  `dmg_types_v`, `ignore_status_v`, `filter_v`, `rbe_filter_v`) into the private dict (`Py_INCREF`), every dead
  projectile drops them (`Py_DECREF`); tower flags, weapon / projectile private dicts, status params and modifier
  values may hold such OBJ Vals too;
- interning a new string (global table + a new Python str), the speed-table memo in the shared Data, and the global
  dict-insertion stamp counter (`fs_bloons.cpp g_stamp`, a plain `u64`).

So every board with towers steps with the GIL; removing the `PyObject*` from the live state is the C4 layout work.
On a tower-free field the GIL is released (the strings such ticks may intern are interned at module init,
`_cfull.PREWARMED`, checked against the sources by a test; the speed tables of the reachable rounds are filled
first). Engine work is serialized by one process-wide lock (two Sims never tick at once, because of `g_stamp` and
the shared memo), so the release lets other Python threads run while a Sim steps, not several Sims in parallel;
a Sim being stepped GIL-free raises `RuntimeError` if another thread touches it. `_cfull.gil_stats()` counts the
ticks run each way and strings interned without the GIL (always 0 in the tests); `_cfull.set_release_gil(False)`
switches the release off. Training parallelism is processes.

**Per-call overhead** (a finished match, so no tick runs; ns per call, this machine):

| call | main (before) | `cpp-proc` |
|---|---|---|
| `Sim.step(1)` | 67 | 31 |
| `Sim.step(1, False, stop)` | 91 | 41 |
| `Rollout.step(1)` | 148 | 94 |
| `Rollout.step(1, stop=StopWhen(...))` | 195 | 106 |

`Sim.step` is a vectorcall method (no argument tuple / keyword parsing, result tuple built directly); `Rollout.step`
makes one native call for the common case and reuses the packed `StopWhen` while the same object is passed;
`StopWhen` is evaluated in C++ (C3). Against a meta-board tick of ~6 µs the remaining overhead is < 2 % even at
`step(1)`. `Rollout.clone` is 21 µs (`Sim.clone` 5 µs; the rest is `bridge.template_like` copying the event log).

**Digests.** `Rollout.step` never exports or digests; `Match(core="cpp_full", digest_every=None).step(n)` runs one
C++ chunk, writes the state back once and never digests (tested by counting `export_into` / `state_digest`).
`Sim.state_hash(logs=False)` (`fs_hash.cpp`, also `Rollout.state_hash()`, `fast.state_hash(ms, gd)`) is a 64-bit
hash of the export pack computed in C++ (~33 µs on a round-6 meta board vs 3–14 ms for an export + `state_digest`):
every field the export writes, in pack order, type-tagged (floats by bit pattern, strings by content, sets
order-independent, dataclasses by fields; a tower's spec index hashed as its spec key, since indices depend on the
process's compile order). It is **not** the Python `state_digest` (compare hashes with hashes), but it is stable
across runs and processes, equal across clones, and equal for a Python-stepped state imported with
`fast.state_hash`. `logs=True` adds the event / action-result logs since the last export.

Tests: `tests/fast/test_pool.py` (fast: 2 workers x 2 matches, determinism inline / 1 / 2 workers, refusals of an
IceTower loadout / a Python tick / Tower Boost / a worker exception / a dead worker / a digest mismatch, Python
check and replay, `state_hash`, GIL release with a spinning thread, threads vs sequential, prewarm coverage,
no export / digest without `digest_every`; slow: 32 matches on 16 workers with a 1/16 Python sample, outcomes
equal on 3 workers).

### 10.11 Phase C final numbers (2026-10-18, main 2953e3f + `cpp-obs`, measured at b104f9a)

The final gate after every package and `cpp-perf` were merged (branch `verify-c`, ABI 17).

**Gates.**
- Slow native sweeps on main 2953e3f, every file passed: `test_sweep_native.py` 21 / 21 (every loadout tower, run
  per tower group), `test_tasks_native.py` 41, `test_powers_native.py` 21, `test_aircraft_native.py` 15,
  `test_aircraft_launched.py` 3, `test_move_native.py` 15, `test_modifiers_native.py` 10, `test_ice_native.py` 5,
  `test_subtowers_native.py` 17, `test_collect_native.py` 5 (`test_status_native.py` and `test_actions_native.py`
  have no slow tests). `test_pool.py` slow (32 matches on 16 workers): 1 passed, after the `cpp-obs` merge.
- `tools/diff_streams.py --preset slow --update-allowlist`: every stream equal, 100 % native on the six meta maps;
  `tests/ci/known_fallbacks.json` unchanged (8 entries). After the merge of main (b104f9a), `--preset fast`: every
  stream equal, exit 0.
- `tools/sweep_towers.py --write-verdicts`: `tests/fast/sweep_verdicts.json` unchanged.

**Benchmark.** `tools/bench_sim.py suite --cache-dir <fresh>` at b104f9a, both engine groups, fresh snapshot cache,
suite wall 712 s. **The machine was loaded** (load average 37–41 on 16 cores, four agents running pools), so every
number below is a lower bound: py and cpp ran about 2× slower than the §10.3 baseline on the same snapshots, and
cpp_full on the late boards about 1.5–3× slower than §10.9's quiet-machine run. Compare columns within this table;
for the per-board C++ speed on a quiet machine use §10.9.

Meta vs meta, medians over the maps that reach the round (ticks/s; clone in ms; cpp_full is native on every row):

| Round | step py | step cpp | step cpp_full (range) | players py | players cpp_full | rollout py | rollout cpp_full (range) | clone py | clone cpp_full |
|---|---|---|---|---|---|---|---|---|---|
| 5 | 846 | 1,628 | **302k** (221k–408k) | 573 | 1,863 | 713 | 194k (50k–315k) | 0.32 | 0.010 |
| 12 | 637 | 1,089 | **211k** (86k–249k) | 630 | 1,549 | 712 | 222k (32k–266k) | 0.38 | 0.016 |
| 20 | 479 | 746 | **78k** (38k–103k) | 455 | 1,153 | 693 | 145k (48k–166k) | 0.37 | 0.014 |
| 30 | 230 | 425 | **32k** (19k–36k) | 229 | 769 | 290 | 50k (45k–68k) | 0.46 | 0.027 |

Overall medians: step 503 / 992 / 103k, players 446 / 747 / 1,252, rollout 583 / 981 / 162k, clone 0.372 / 0.477 /
0.015 ms (py / cpp / cpp_full). The `players` phase drives `Match(core="cpp_full")` with the Python observation
builder (§10.12: a `Match` has no live C++ state), so the scripted players dominate it; the pool's native
observations are measured by `train_smoke` below.

Rushes and fields (ticks/s; clone ms):

| Scenario | Peaks (bloons / proj. / towers) | py | cpp | cpp_full |
|---|---|---|---|---|
| rush r13: boosted regrow zebras ×5 per side (6 maps) | 75–167 / 7–20 / 10–12 | 226–512 | 581–724 | 36.2k–80.6k (native) |
| rush r22: BFB + ZOMG + MOAB, boosted (5 maps) | 229–359 / 15–18 / 14 | 167–339 | 404–699 | 27.6k–54.1k (native) |
| dense (park r28, 12 towers) | 241 / 8 / 12 | 279 | 772 | 19.8k (native); clone 0.011 |
| zoo (Dart / Tack / Super t2, r25) | 288 / 27 / 12 | 462 | 1,445 | 67.4k (native); clone 0.004 |
| idle (no towers, r28, Bloon Boost) | 56 / 0 / 0 | 5,060 | 28,697 | 950k (native); clone 0.003 |

**Digest check:** 77 windows compared across py, cpp and cpp_full, 0 mismatches.

**Rerun on a lighter machine (2026-10-18, main 319989b = the table above + `cpp-perf2` §10.13, ABI 17).**
`tools/bench_sim.py suite --cache-dir scratch/bench_cache_fresh` (new, empty cache), suite wall 441 s, load average
4.0–6.9 during the run (mean 4.9; a slow native sweep and two other agents still running, 16 cores). Digest check: 77
windows, 0 mismatches. Both columns are medians over the maps that reach the round (ticks/s, clone in ms); the right
column differs from the left by the load **and** by the C4b engine changes, so only py / cpp compare load alone.

| Round | step py | | step cpp | | step cpp_full | | players cpp_full | | rollout cpp_full | | clone cpp_full | |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| | load ~40 | load ~5 | load ~40 | load ~5 | load ~40 | load ~5 | load ~40 | load ~5 | load ~40 | load ~5 | load ~40 | load ~5 |
| 5 | 846 | 1,360 | 1,628 | 2,977 | 302k | **394k** (303k–481k) | 1,863 | 3,276 | 194k | 270k | 0.010 | 0.009 |
| 12 | 637 | 994 | 1,089 | 2,019 | 211k | **307k** (290k–346k) | 1,549 | 2,963 | 222k | 284k | 0.016 | 0.014 |
| 20 | 479 | 567 | 746 | 1,279 | 78k | **130k** (124k–142k) | 1,153 | 2,245 | 145k | 199k | 0.014 | 0.013 |
| 30 | 230 | 295 | 425 | 798 | 32k | **53.2k** (50.5k–55.0k) | 769 | 1,473 | 50k | 70.6k | 0.027 | 0.017 |

Overall medians at load ~5: step 910 / 1,954 / 302k, players 819 / 1,528 / 2,752, rollout 888 / 1,764 / 216k,
clone 0.337 / 0.336 / 0.012 ms (py / cpp / cpp_full). The `players` column is still the Python observation builder on
a `Match` (see above); the pool's native observations run ~62k ticks/s per r30 match (train_smoke below).

| Scenario | py (load ~40 / ~5) | cpp (load ~40 / ~5) | cpp_full (load ~40 / ~5) |
|---|---|---|---|
| rush r13 (6 maps) | 226–512 / 480–591 | 581–724 / 1,029–1,382 | 36.2k–80.6k / **79.4k–111k** |
| rush r22 (5 maps) | 167–339 / 347–395 | 404–699 / 858–1,065 | 27.6k–54.1k / **63.2k–82.7k** |
| dense (park r28) | 279 / 424 | 772 / 1,234 | 19.8k / **83.8k**; clone 0.004 ms |
| zoo (r25) | 462 / 692 | 1,445 / 2,138 | 67.4k / **86.9k**; clone 0.004 ms |
| idle (r28) | 5,060 / 7,783 | 28,697 / 30,791 | 950k / **1.13M**; clone 0.002 ms |

Against the 100k-per-round target at load ~5: met at rounds 5, 12 and 20 (every map at r20: 124k–142k), missed at
round 30 (50.5k–55.0k, about 1.9× short) and on `dense` (83.8k) and the zoo (86.9k); r13 rushes reach 79k–111k.

**Against the baseline and the target.** The §10.3 / §10.4 Python baseline ran 300–1,400 ticks/s on these boards
(1,389 at round 5, 302 at round 30). Every meta, rush and field window now runs natively: even on the loaded machine
cpp_full is 140–360× this run's py medians (round 5: 302k vs 846; round 30: 32k vs 230) and 107–217× the quiet
baseline medians. The 100k-per-round target is met at rounds 5 and 12 (medians 302k / 211k; mine and park r12 dipped
to 86k / 98k under load), reached at round 20 only on park (103k; median 78k here, 94k–109k on the quiet machine in
§10.9), and missed at round 30 (32k here, 35k–41k quiet: about 3× short) and on `dense` (19.8k here, 60k quiet). The
next work for the late boards is §10.9's list (cheaper eligibility walk, compaction folded into the grid build,
pooled row vectors for the children).

**train_smoke** (2026-10-18, main 319989b, ABI 17; 16 cores, load average 6–9 during the runs, a slow native sweep
and two other agents running). Gate run: `tools/train_smoke.py --matches 24 --workers 8 --maps
hydro_dam,park,mine,interchange,swamp,the_rift --rounds 30 --seed 7 --check-digests --tower-powers --obs both`:
**exit 0, no `PoolError`**, every match strict native (the pool fails on any Python tick), outcomes (end tick, end
round, lives, winner, `state_hash`) identical between the native and the Python observation builder on all 24
matches, and the 2 Python-engine digest re-runs matched. The same command without `--check-digests` gives the
throughput (the digest re-runs on the Python engine dominate the gate run's native row: 52.1 s wall, 0.46 matches/s):

| observations | workers | wall | matches/s | ticks/s (sum of match ticks / wall) | per match (mean 37,235 ticks) |
|---|---|---|---|---|---|
| native (`Rollout.observe`) | 8 | 2.55 s | **9.43** | **351k** | 0.60 s |
| Python builder (C5 path) | 8 | 18.25 s | 1.31 | 49.0k | 5.19 s |

The native observation path makes a round-30 meta-vs-meta match about 8.6× cheaper than the Python builder (0.60 s
vs 5.19 s per match in a worker), i.e. ~62k ticks/s inside a match including both scripted players' decisions every
6 ticks (44k per worker over the wall time); 24 matches are only 3 per worker, so start-up and the longest match weigh on the wall time.

### 10.12 Native observation path (2026-10-18, branch `cpp-obs`)

§10.10 left ~85 % of a pooled scripted match in Python: every decision exported the state and rebuilt the
`Observation` with `build_observation`. The observation now comes from C++.

**API.**

- `Sim.observation(player, vis, since_tick, pre_events, pre_results)` (`bloonsim/cpp/full/fs_obs.cpp`, one include
  in `fullsim.cpp`) builds exactly what `match.observation.build_observation(state, gd, player, visibility,
  since_tick)` returns, on the live C++ state: own board (towers with type, id, position, p1 / p2, kind, targeting,
  `ability_ready` from the weapon phases and `Mod.AbilityCooldown`, sell value, facing), cash, income, lives,
  powers with uses and cooldown (`powers.cooldown_of` incl. `boost_reducer`), the send menu (`sends.quote` for the
  plain / camo / regrow variant of every send: Budget Bloons and Monkey Town included), bloons (id, type, camo,
  regrow, position, route, distance, route length, health when `bloon_health` allows), collectables, the queue
  against the player (when `opponent_send_queue` allows), the round phase, next round / income timers, the
  visibility-filtered events and the player's own action results since `since_tick`, match over / winner. The
  opponent's fields are gated as in Python: cash / income / lives EXACT, NET_SYNCED (the observer's
  `synced_opponent_*`) or HIDDEN, towers (targeting only when `opponent_tower_targeting` allows), bloons,
  collectables, power state, loadout; the opponent board's incoming sends are their queue plus the observer's sends
  in flight.
- The result is the existing Python dataclasses, not a pack: `_cfull.obs_register` (called once per process by
  `bloonsim/fast/obs.py`) receives `Observation`, `PlayerView`, `BoardView`, `TowerView`, `BloonView`,
  `CollectableView`, `PowerView`, `SendView`, `SendOption`, `Event`, `ActionResult` and the `EventKind` /
  `RejectReason` members; it checks that each class is a slots dataclass whose fields are exactly the ones the builder
  fills, and records the slot offsets. An object is then `tp_alloc` + direct slot writes (no `__init__`, which costs
  ~1 µs per frozen dataclass and would have kept a 200-bloon observation at ~0.2 ms). The objects pickle, deep-copy,
  compare, `replace` and stay frozen like Python-built ones (tested, with a reference-leak check).
- `VisibilityConfig` is packed once per object (`obs.vis_pack`, identity-cached, no `hash()`): 11 codes plus a bit
  mask of the opponent event kinds it reveals (`OPPONENT_EVENT_VISIBILITY`, NET_SYNCED cash / income / lives
  events hidden).
- Logs. A Rollout's events / action results since its last export live in the Sim (`new_events` / `new_results`);
  older ones in the Python mirror. `Rollout.observe` passes the mirror's part since `since_tick` (normally empty:
  the pool never exports) as `pre_events` / `pre_results`; the C++ side applies `EventLog.since`'s scan from the end
  over the concatenation, so the merge is the Python list exactly.
- `Rollout.observe(player, visibility=None, since_tick=0, native=None)`: native while the Rollout is native; else, or
  when a field is not native (`Sim.observation` returns the reason as a str, e.g. a stale weapon pack without
  `cooldown_time`), the Python builder on the exported state, counted in `Rollout.obs_fallbacks` under a
  `FallbackReason` of the new kind `observation` (or the Rollout's own reason); a `require_native` Rollout raises
  `NativeRequired` instead. `native=False` (or `BLOONSIM_NATIVE_OBS=0`, `obs.NATIVE_OBSERVATION`) always uses the
  Python builder.
- `Sim.outcome()` / `Rollout.outcome()` -> `RolloutOutcome(tick, round, over, winner, reason, lives, cash, income,
  rejected)` without an export. `MatchOutcome` gains `cash` / `income`; the pool reads the outcome this way, so a
  pooled match never exports (a checked job exports once, for its digest).
- Wiring: `pool._play` observes with `Rollout.observe` (`MatchJob.native_obs`, default True; False is the C5 path);
  `runner.drive_rollout(r, slots, n)` is `runner.drive` on a Rollout with native observations (`start_players`
  accepts a Rollout). `Match.observe` / `runner.drive` keep the Python builder: a `Match` holds its state in Python
  between steps (`core="cpp_full"` imports and writes back around every `step`), so there is no live C++ state.
- No engine change, no ABI change (17): the observation is a new call. The only data-pack addition is an optional
  weapon key `cooldown_time` (f32 `CooldownTime`, the base of `abilities.ability_cooldown`, which differs from
  `base_cooldown` by `CooldownTimeMultiplier`); an older pack leaves it absent and the observation falls back.
  `"boost_reducer"` is in PREWARM. The call holds the GIL (it creates Python objects), reads the state only, never
  exports or digests, and is refused (`RuntimeError`) while another thread steps the Sim GIL-free.

**Gate: equality with the Python builder** (`tests/fast/test_observation_native.py`, field by field with types, `-0.0`
and float repr). Two identical Rollouts (one cloned from the other at the start, the same actions submitted to
both): the native one is only observed natively (never exported), the other is exported and observed with
`build_observation`. Compared: pooled meta mirrors on park and mine for 5 rounds at every decision tick (both
players; the players act on the native observation), with four visibilities (default, all EXACT, NET_SYNCED where
it exists, all HIDDEN) and `since_tick` = the previous decision and 0 every 4th decision; the 59 zoos of
`tests/fast/zoos.py` (every fixed zoo plus `meta`: statuses, aircraft, sub-towers, abilities, collectables and
banks, powers, camo / regrow sends) every 30 ticks for up to 600 ticks; three random action streams (`tools/diff_streams.py` RandomActionPlayer: every
action kind, rejects, Python fallback ticks, whose exports exercise the mirror merge); an explicit export in the
middle of a match; `drive_rollout` against `run_headless_match(core="py")` (digest-equal, no export); the pool with
native and Python observations (same outcomes); the native objects as ordinary dataclasses (pickle, deepcopy,
frozen, no reference leak). 69 tests.

**Per decision** (meta mirrors to round 8 on park / mine / hydro_dam / interchange, 14.5k decisions, mean 68 / max
209 bloons and 6 / max 10 towers visible; one process, this machine, other jobs running):

| | median | mean |
|---|---|---|
| C5 path: export + `build_observation` (`observe(native=False)`) | 360 µs | 725 µs |
| native `Rollout.observe` (incl. ~3 µs of Python wrapper) | 11.6 µs | 12–33 µs |
| scripted `act` | 13 µs | 13–22 µs |

**Matches/s** (`tools/train_smoke.py --rounds 8 --obs both --replay`, 64 matches, spawn; same build, same machine,
minutes apart; "native" vs "python" observations, every outcome and `state_hash` equal between the two):

| workers | python obs: matches/s (ticks/s) | native obs: matches/s (ticks/s) | × | replay (no players) |
|---|---|---|---|---|
| 1 | 0.39 (4.3k), 2.55 s per match | **3.32 (36k)**, 0.30 s per match | 8.5 | 7.1 (78k) |
| 8 | 1.92 (21k) | **21.5 (234k)**; 512 matches: 20.3 (221k) | 11 | 31.5 (343k) |
| 16 | 3.05 (33k) | **21.7 (236k)**; 512 matches: **32.4 (352k)** | 7–11 | 33.4 (363k) |

(The 64-match runs at 8 / 16 workers last ~3 s, half of it worker start-up; the 512-match runs are the steady state.
The python column is slower than §10.10's table because this machine was busier: compare columns, not sections.)

**What Python dominates now.** cProfile of one pooled park match (10.6k ticks, 3,538 decisions): `Sim.step` 30–40 %,
the scripted player 35–40 % (`ScriptedPlayer.act` ~13 µs per decision: `_eco` ~25 %, `_step_is_done` / `throughput`
/ `_update_alert`), `Sim.observation` ~10 %, the loop and `Rollout.observe` wrapper ~10 %. A scripted match is no
longer bounded by observation building; with players it runs at about half the replay (engine-only) speed. The next
gains are the players' own logic (a policy evaluated in batch, or the scripted plan in C++) and the engine itself
(§10.9's late-board work).

### 10.13 C4b: late boards (2026-10-18, branch `cpp-perf2`)

C4b continues C4a (§10.9) on the boards that matter for training: meta rounds 20 and 30, `dense` and the zoo. Every
change keeps the reference's float32 operations in their order (no FMA, `-ffp-contract=off`), its tie rules, scan
orders, container orders and RNG draw order. Gates after every step: the 53 zoos of §10.9 strict every tick
(`tools/diff_engines.py --strict --every 1 --ticks 1800`, every tick native, no divergence) and the board digests
equal to main (park r30 `a26dc0b7b4e25879`, mine r30 `487d7d1cfa79b59a`, dense `da425c7344df6b67`); at the end
`tests/fast` + `tests/ci` + `tests/conformance -m "not slow"` (with `test_observation_native.py` and
`tests/decision/test_own_field_sends.py`), `tools/diff_streams.py --preset fast`, and the slow native sweeps
(`test_sweep_native.py`, `test_tasks_native.py -m slow`). No `bloonsim` Python change (only `tools/build_core.py --sample`), no golden change,
ABI 17 (internal state
only; `fs_obs.cpp` reads no field that moved).

Results at the end (main c8dbc1f merged): zoos 53/53 strict every tick (after every step and on the last engine
code); `tests/fast` + `tests/conformance -m "not slow"` 1,387 passed up to `test_no_nondeterministic_imports`, which
fails on main's own `decision/planner.py` (`import random`, `import time`; earlier `decision/killfinder.py`), not on
anything here, and the rest of conformance with `test_own_field_sends.py` 1,194 passed, 23 xfailed; `tests/ci`
passed with the previous merge (0d7a37a + 33b2a4f); `test_observation_native.py` + `test_own_field_sends.py` 71
passed; `diff_streams --preset fast` every stream equal, exit 0; `test_tasks_native.py -m slow` 41 passed. The slow
`test_sweep_native.py` was stopped unfinished at wrap-up and still has to be run on the merged branch.

**How it was measured.** The machine is shared with other agents, so wall-clock numbers swing by up to 1.5× between
runs, and the FS_PROFILE scope timers (wall clock) are inflated by preemption under load. C4b therefore compares builds
by **thread CPU time**: `ab.py`-style runs alternate a detached worktree at main 2953e3f and the branch, in
subprocesses, 1,800 ticks per board, 3 rounds × 3 runs, best of each. Time is attributed with a new **SIGPROF
sampler**: `tools/build_core.py --only full --sample` builds FS_PROFILE without the scope timers (the counters stay)
and adds `_cfull.prof_sample(hz)` / `_cfull.prof_samples()`, which return the interrupted pc and the frame-pointer
chain of each sample (ITIMER_PROF, CPU time, so preemption does not skew it). Symbols come from `nm -n` on the module,
instructions from `otool -tv`, outside-module pcs from `dladdr`. `FS_SPLIT` / `FS_INLINE_SPLIT` (fs_decl.h) keep
chosen kernels out of line in the sample build only, so they get their own rows; the release build inlines them.

**Throughput, thread CPU time (ticks/s, one core; main 2953e3f vs cpp-perf2, same machine, alternating).**

| board | before (main) | after (cpp-perf2) | × |
|---|---|---|---|
| meta r30 park | 32.2k | **46.8k** | 1.45 |
| meta r30 mine | 38.2k | **50.8k** | 1.33 |
| meta r30 interchange | 35.3k | **49.2k** | 1.39 |
| meta r30 the_rift | 37.4k | **51.0k** | 1.36 |
| dense (round 28) | 55.8k | **77.8k** | 1.39 |
| zoo (round 25) | 76.2k | **81.0k** | 1.06 |

These were measured on a loaded machine (other agents' test suites running), which is why CPU time and alternation
are used; the ratios are reproducible to a few percent across runs, the absolute numbers less so. The digests are
equal on both sides. For reference, `bench_sim.py training` wall-clock numbers of main at the start of C4b (same
machine, also loaded): r20 hydro_dam / interchange / mine / park / the_rift 98.8k / 90.7k / 97.7k / 102.8k / 90.1k;
r30 interchange / mine / park / the_rift 37.0k / 39.2k / 33.3k / 39.1k; dense 57.3k; zoo 78.9k; idle 1.02M; fork +
rollout r20 166k / 140k / 145k / 168k / 133k, r30 45.3k / 70.0k / 52.2k / 49.5k.

**Full `bench_sim` suite after the merge** (main 319989b, fresh cache, load average 4.0–6.9, wall clock; full table
in §10.11): step r20 hydro_dam / interchange / mine / park / the_rift 129.8k / 126.4k / 133.1k / 141.6k / 124.0k
(1.31–1.39× the start-of-C4b numbers above); r30 interchange / mine / park / the_rift 51.5k / 54.8k / 50.5k / 55.0k
(1.39 / 1.40 / 1.52 / 1.41×, in line with the CPU-time A/B); dense 83.8k (1.46×); zoo 86.9k (1.10×); idle 1.13M;
fork + rollout r20 210.5k / 198.8k / 196.2k / 216.2k / 172.9k, r30 61.8k / 96.7k / 72.9k / 68.3k. The start-of-C4b
numbers were taken under heavier load, so part of each ratio is the machine; the r20 gain is of the same order as
r30's, as expected.

**Per-kernel profile, park r30.** "Before" is §10.9's profile build of main (scope timers, µs per tick, the timers
add ~20 ns per scope); "after" is the SIGPROF sample of cpp-perf2 (3,245 samples over 200 × 1,171 ticks) scaled to
the measured 21.4 µs per tick (46.8k ticks/s thread time). The two methods differ, so compare shares more than the
last digit.

| phase / kernel | before µs (main, timers) | after µs (sample) | after share |
|---|---|---|---|
| tick | 36.4 (31.1 µs thread time unprofiled) | 21.4 | 100 % |
| BLOONS | 11.3 | 9.4 | 44 % |
| · grid build | 3.2 | 3.4 | 16 % |
| · move | 2.2 | 1.8 | 8 % |
| · pops (pop_recursive) | 1.8 | 1.6 | 8 % |
| · compaction | 1.4 | 1.2 (0.8 of it memmove) | 6 % |
| · statuses | 0.8 | 0.9 | 4 % |
| TOWERS | 17.4 | 5.8 | 27 % |
| · First / Last scans (select_target) | 9.8 | 3.3 | 15 % |
| TASKS (live tasks) | 6.9 | 3.8 | 18 % |
| · collision | 2.2 | 1.9 | 9 % |
| malloc / free (all callers) | 68 `operator new` per tick | ~1.0 | ~5 % |

TOWERS fell by two thirds: the eligibility walk now reads the grid record of a row instead of the bloon columns
whenever the row has not moved since the build, and about 70 % of the scans are answered by the memo. BLOONS is now
the largest phase: the grid build (16 %) and the move (8 %) are per bloon and were only tidied, not restructured.

**What changed, per kernel.**

- **Per-row moved marks** (081e9c2). `g.moved` was set on almost every late tick (a Bloonchipper suck, an RTS pull,
  a knockback status), which switched every scan to the slow live path. `grid_mark_moved(g, row)` (fs_decl.h) now sets
  `g.moved` and marks the row, its cell and its column (`Grid::rmoved / cell_moved / col_moved`, cleared per build);
  all 9 writers (8 in fs_status.cpp, the RTS pull in fs_projectiles.cpp) call it. A scan treats a cell as *clean* when
  nothing moved or the cell carries no mark, and only dirty cells take the live path.
- **Grid records** (081e9c2). `Grid::Rec {d2e, x, y, addon, rbe, row}` in grid order replaces `gd2e / grbe`: the scan
  of a clean cell compares on the record and tests the range on the record's position and hit addon before touching
  any bloon column; the `beats` test runs before `ok`, so rows that cannot win skip the eligibility test. Circle
  pruning per column / cell is unchanged but honours the dirty marks.
- **Force-inlined lambdas** (081e9c2, 09cf6ab). The scan, eligibility, range-query, collision-test and move lambdas
  were out of line and read their captures through memory; `FS_INLINE` (always_inline) on them was the largest single
  gain of C4a/C4b's kind. The move kernel and `route_point` read the bloon columns through hoisted local pointers (a u8
  store aliases everything and forced the column pointers to reload).
- **Packed grid sort key** (081e9c2, e15c74d). `(d2e NaN last, -rbe)` as one u64 (`sort_key`: order-preserving bits of
  d2e with -0 as +0 and every NaN above +inf, then -rbe + 2³¹); the cell insertion sort, the large-cell `std::sort` and
  the small-field sort compare the key and then the row. When an -rbe does not fit 32 bits the float comparator is
  used as before.
- **Chain lightning** (09cf6ab). `chain_attack` takes its last passing row by walking the candidate list from the back
  and stopping at the first pass, instead of testing every row.
- **Fewer allocations** (bacd3b6). `clear_status_effects` and `status_on_pop` sort / filter on stack arrays and a
  `Scratch<StatusInst>`; `run_proj_children` keeps its path buffer across children; `run_children` and `fire` reuse one
  `TCtx` per call; `aoe_apply` filters in place and builds the one-row id list once per row.
- **Compaction by spans** (bacd3b6). `compact` copies the surviving rows as runs with one `memmove` per run per column
  when there are few runs (`nruns * 8 <= m`), and rebuilds the sparse per-row maps (overflow, last damage type, engine
  flags) by span too, resetting absent entries to `T()`.
- **TOWERS scan memo** (033e20f). `select_target` is a pure function of the bloons, the grid and its arguments. During
  `process_towers` the bloons change only through `run_task` and `remove_tower`, which now bump `Ctx::task_epoch`. The
  memo (`Ctx::memo`, enabled by a RAII scope inside `process_towers` only) answers a scan whose arguments (side, point,
  range, origin, facing, arc, camo / underground flags, mode, filter pointer when active) equal the previous one while
  the epoch, the grid `build_id` and the tick are unchanged. Unknown modes (which report) are never memoised. A
  tower's several weapon slots (a Wizard's, for instance) usually ask the same question, which is where the ~70 % hit rate comes from.
- **Branchless `Bloons::row_of`** (033e20f), a lower bound without a data-dependent branch.

**Exactness traps (in addition to §10.9's and `cpp_resync_a/b.md` §B8).**

- A grid record is a copy of the bloon at build time. Every shortcut that reads it must check the row's moved mark
  (and `g.moved` for the overflow cell and for the whole-grid shortcut); a writer that moves a bloon without
  `grid_mark_moved` would make a scan pick a stale position. The 9 writers are listed above; a new one must use it.
- The memo key must include everything the scan reads: the grid's `build_id` (a rebuild with the same bloon count
  gives different rows), the tick, the task epoch (a projectile spawned by a slot can pop a bloon before the next
  slot scans), and the filter (a slot-specific filter is part of the question). The memo is invalidated on entry to
  and exit from `process_towers`, so nothing outside TOWERS sees it.
- `Scratch` leases are thread-local pools: a lease of objects holding Python references (StatusInst) must be cleared
  at release, or the pool outlives the interpreter and frees them at process exit (supply_drop's zoo exited 139 until
  `~Scratch` cleared the vector).
- Compaction of the sparse per-row maps must reset an entry with no source to `T()`, not leave the old value: a
  stale overflow / engine-flag entry is invisible until a later pop reads it.
- The packed key and the float comparator are the same strict total order only because `sort_key` maps -0 to +0 and
  every NaN to one value above +inf (`eq_nan` / `lt_nan_last`); ties then fall to the row, as before.
- Tried and dropped: a window-cell cache (a thread-local direct-mapped table of the cells a range window visits,
  keyed by window, point and radius) was slower than the double arithmetic it saved (TLV access and hashing); grid
  records without the per-row marks gained nothing because `g.moved` was set on nearly every late tick.

**The gap to 100k ticks/s.** Not met: the r30 boards run at 46.8k–51.0k ticks/s thread time (1.33–1.45× main),
`dense` at 77.8k, so the r30 boards need another ~2×. The sample shows no single kernel above 16 %: the remaining
time is spread over the grid build, the move, the scans, collision, pops and compaction. Next steps, in expected
order of value:

1. **Incremental grid**: most bloons stay in their cell between ticks; keep the cell lists and patch moved / removed /
   spawned rows (the order inside a cell is by (d2e, -rbe, row), which changes only for rows that moved), instead of
   a full counting sort and insertion sort per tick (~3.4 µs at park r30).
2. **Compaction deferred or folded into the grid build** (the memmove of every column is ~0.8 µs at park r30), or
   column storage that tolerates holes until the build.
3. **Per-weapon cell lists** cached in `WeaponSt` (a tower does not move, so the cells inside its range are fixed;
   only the rows change).
4. **A multi-entry memo** (a few recent questions instead of one), for boards where slots of different towers
   interleave.
5. **Smaller task records**: `Task` is 1,632 bytes, and every projectile spawn writes and every collision reads one;
   a small inline vector for `TCtx::path` and splitting cold fields would cut the memset / memmove under `emplace_back`.
6. The per-bloon move (route point lookup and status speed) is at ~1.8 µs; a SIMD-friendly layout of the status speed
   multipliers would be the next step there.

### 10.14 C9 wave 1: allocation and compaction (2026-10-19/20, branch `sim-c9-alloc`)

Items C9-1, C9-4 … C9-8 of `docs/simulator/C8_C9_PLAN_2026-10-19.md` §2 on base main 42fae5e, plus
`tools/prof_boards.py`. Internal layout only: no pack change, ABI 17, no new flags, FMA scan clean.

**How it was measured.** The machine ran other agents' jobs throughout (load average 5–12 on 16 cores), so builds
are compared by **thread CPU time, alternating** (§10.13's method): each build is a copied `_cfull` module, loaded in
its own subprocess, 1,800 ticks per board, best of 3 windows per run, 4 alternating runs. Wall-clock
`bench_sim.py training` numbers (one window, fresh cache `scratch/bench_cache_sim-c9-alloc`) are given for the
record; they move by several percent with the load. Profiles: `tools/build_core.py --only full --profile`, main
and branch profile builds run back to back on the same board (`tools/prof_boards.py` prints the same table for one
build).

**Throughput, thread CPU time (ticks/s, one core; same run, alternating; load 7–9).**

| board | main 42fae5e | + C9-1 | + C9-4 / 5 / 6 | + C9-7 / 8 (branch end) | × |
|---|---|---|---|---|---|
| meta r30 park | 49,585 | 51,079 | 52,337 | 52,234 | 1.05 |
| meta r30 mine | 54,012 | 55,149 | 56,836 | 56,921 | 1.05 |
| meta r30 interchange | 51,900 | 53,700 | 54,660 | 54,585 | 1.05 |
| dense (park r28) | 82,369 | 83,849 | 85,689 | 85,314 | 1.04 |
| zoo (r25) | 84,860 | 84,904 | 86,245 | 85,822 | 1.01 |

Digests equal in every window of every build: park r30 `a26dc0b7b4e25879`, mine r30 `487d7d1cfa79b59a`,
interchange r30 `e8fb3f5f095591dc`, dense `da425c7344df6b67`, zoo `1fba55a1e67cf784`; 0 Python ticks.
`Rollout.clone` unchanged (park 0.0116 → 0.0117 ms, mine 0.0219 → 0.0221, dense 0.0035 → 0.0035).

**Wall clock, `bench_sim.py training --kinds meta,fields --snap-rounds 30`** (step without players, one window):
before (load ~7) park 49,096 / mine 53,352 / interchange 51,151, dense 80,678, zoo 83,827; after (load ~5) 51,504 /
56,503 / 54,763, dense 85,244, zoo 85,019; fork + rollout r30 70.6k / 93.4k / 58.1k → 73.1k / 99.6k / 65.5k. Best of 3
with `tools/prof_boards.py --fields`: before (load 7.2) 51.3k / 56.6k / 53.1k / 85.7k / 83.8k, after (load 5.1)
51.8k / 57.2k / 54.8k / 85.4k / 85.4k.

**Profile, park r30 (profile builds back to back, load ~5, µs per tick | operator new per tick).**

| row | main | branch |
|---|---|---|
| tick (thread CPU, best window) | 24.84 | 23.82 |
| BLOONS | 11.08 \| 20.2 | 10.03 \| 9.3 |
| · bloon compaction | 1.94 | 0.51 |
| · build_grid | 3.07 | 3.30 |
| · bloon move | 1.81 | 1.97 |
| · pops / leaks / regrows | 1.60 \| 9.2 | 1.59 \| 9.2 |
| · tick_statuses | 0.80 \| 10.9 | 0.65 \| 0.0 |
| TASKS | 4.17 \| 19.6 | 4.11 \| 14.4 |
| · projectile collide | 1.86 \| 13.3 | 1.82 \| 9.9 |
| TOWERS (untouched) | 8.77 | 8.85 |
| operator new per tick | 44.6 | 28.4 |

**Per item.**

- **C9-1 lazy compaction** (`fs_bloons.cpp purge_dead`, `Bloons::purged / n_purged`). At the point where
  `BloonTable.compact` runs, the dead rows not yet purged are marked and lose their sparse entries; the column move
  (`compact`) runs only past a quarter of the table or 64 purged rows. Readers that stand for the reference's table
  skip purged rows: `row_of` (a purged id is absent, as after the reference's compaction), `build_grid` (bins the kept
  rows through a branch-free kept-row list), `bloons_to` (gathers the kept rows), `bloons_from` (no purged rows after
  an import), `Sim.n_bloons`; `bloon_views`, the status loops, `status_refs_tower` and `sparse_to` already skip them
  (dead, no sparse entries). `compact`'s non-trivial sparse move no longer builds a default list for an already
  empty slot. Gain ~0.7 µs at park (1.02–1.035×), not the 1.5 µs estimated: compaction fell by 1.4 µs, but the purged
  rows (on average ~10 % of the rows) cost ~0.7 µs in the per-row passes (grid build +0.2, move +0.15, the BLOONS
  passes +0.3; scattered dead rows also cost branch mispredictions). Tried and dropped: compacting every tick with
  the cheaper sparse move (equal to main), a threshold of 16 rows (between main and 64) or of half the table / 128
  rows (no better than 64), and a branch-free swap-based sparse move (slower than move-or-clear). Pinned by
  `tests/fast/test_lazy_compaction.py` (purged rows present and the real compaction run on both fields, `n_bloons`
  equal to the reference table's length every 20 ticks, digests equal; a clone with purged rows and an export /
  re-import step on equal), through `Sim.bloon_rows(side)` (test accessor).
- **C9-5 status allocations.** `st_sorted_bits` and `dr_process`'s timer keys use a stack list (16 inline u64);
  the DiminishingReturns keys were the 10.9 allocations per tick of `tick_statuses` at park (now 0, −0.15 µs).
- **C9-4 collision.** `ring_add` reserves `HIT_MEMORY_RING + 1` once; `Grid::Rec` gets the type's `radius`
  (appended) and `collide_rows` reads the position and radius of an unmoved row from its record (the per-row moved
  marks, as the scans). Collide allocations 13.3 → 9.9 per tick (with C9-6), time −0.05 µs.
- **C9-6 pop rows.** The child's ring copy reserves the ring's final capacity (its later hits no longer regrow
  it). The planned arena for the `NewRow` payloads is not done: each child row owns its lists (the reference's new
  rows own theirs, and the dead parent's lists stay exported until the next compaction, so they cannot be moved),
  so an arena only moves the allocation from the copy to `fill_row`; pops stay at 9.2 allocations per tick.
- **C9-7 pass fusion.** Leak / active, the status row list and `any_regrow` in one pre-move pass (`any_regrow`
  before the status pass is a superset of the post-move value and only gates a per-row test). Gain within noise.
- **C9-8 grid housekeeping.** `rmoved / cell_moved / col_moved` are cleared only when the previous build set a
  mark (`g.moved`), else only resized. The plan's "records inside the placement loop" is not done: the records
  follow the order after the per-cell sort. Gain within noise.

**Gates.** All 67 named zoos of `tools/diff_engines.py --list-zoos` with `--strict --every 1 --ticks 1800`: 66
equal with every tick native; `group1` stops at tick 0 on the Cobra spec refusal (`task:BoostReducer`, refused on
purpose, C8-6; the same on main). `tests/fast` 325 passed (264 slow skipped); `tests/conformance -m "not slow"` 1,193
passed, 23 xfailed; `tests/ci` 12 passed (fast preset), `known_fallbacks.json` unchanged;
`test_sweep_native.py -m slow` Bloonchipper, MonkeyApprentice, BananaFarm passed; `tools/sweep_towers.py --towers
IceTower` 91 / 91 equal, 0 Python ticks; `test_observation_native.py` + `test_lazy_compaction.py` 71 passed.

**Exactness traps (in addition to §10.13's).**

- A purged row is *not* a dead row: the reference holds this tick's dead rows (grid, export, `row_of`, sparse
  entries) and none of the older ones. Any new reader that walks the rows or looks an id up must skip `purged`
  (or go through `row_of`, the grid or `live_rows()`); a reader that only tests `alive` is right for the row walks
  but not for counts, ids or exports.
- The real compaction must remove every dead row at once (fresh and purged), at the reference's compaction point,
  and reset the marks; a partial compaction would leave a purged row that the reference still holds as dead.
- Do not edit `bloonsim/cpp/full` while a gate runs: the stale-build check makes every later strict zoo refuse the
  build (it looks like 50 zoo failures in 0.2 s each).

**Where wave 1 leaves the r30 boards.** ~52k / 57k / 55k ticks/s thread time (×1.05), far from the 65k of the
plan's §5 #4 and from 100k: the allocation and compaction items are worth ~1 µs of a ~19 µs tick at park. TOWERS
(scans, weapon-slot overhead: `sim-c9-scan`) and the grid build (3.3 µs) are now the largest remaining kernels. The
purged-row overhead suggests that an incremental grid (§2.1 candidate 1) should carry the compaction with it: a
grid that patches moved / dead rows instead of re-binning every row would let the dead rows stay out of every
per-row pass.

### 10.15 C9 wave 1: weapon scan (2026-10-19/20, branch `sim-c9-scan`)

Items C9-2 and C9-3 of `docs/simulator/C8_C9_PLAN_2026-10-19.md` §2 on base main 42fae5e, then main merged (with
`sim-c9-alloc`, `sim-c8-towers`). Internal state only: no pack change, ABI 17, no new flags, FMA scan clean.

**C9-3 weapon-slot overhead outside the scan** (729a541). `Tower::flag_spotter / flag_seq_groups`: set wherever the
key is written (`find_weapon_target`, `runnable_slots_into`, the import), cleared at the pop; false guarantees the key
is absent, so `process_weapon`'s per-slot `dpop(spotter)` and `runnable_slots_into`'s per-tower `dpop(seq_groups)` no
longer scan the flags (10-15 entries of ~96 bytes) when the key is absent. `process_tower` reads `flags["facing"]` once
per tower and `flags["can_target_camo"]` at the first slot that needs it (`TowerReads`, fs_weapons.cpp): on a ground
tower only the import writes them (the fs_aircraft.cpp writers act on aircraft, which `process_tower` never runs);
aircraft keep the per-slot reads. `weapon_sprite_draw` reads `rot_game` and writes `sprite_rot` through slot indices
kept in `WeaponSt` and checked against the key before use (a dict never holds a key twice). Not done: caching
`effective_fire_delay / cooldown` (needs an invalidation on every modifier change).

**C9-2 per-weapon range windows and the inside-cell range skip** (a7dfe0d). `WeaponSt::win` (`WinCache`, fs.h,
inline 88 bytes, so a clone copies it without allocating) holds the slot's own First / Last scan window keyed by
(x, y, r, field origin): the window cells (`grid_window`, now one function shared with the uncached walk), the cells
the circle pruning keeps per column (the same test with a static addon bound over the cell-sized bloon types, which is
>= every build's `g.max_addon`; a column's kept run is widened to a span, so the walk visits the same cells or a few
more, each of which the reference walks anyway; dirty cells are walked as before), and the inside cells. A clean
inside cell's rows skip the float32 range test (`elig_in`). **Inside** = an interior (never border) cell whose
rectangle widened by 0.01 lies within `(f32(r) + min addon)(1 - 1e-5) - 1` of the world point. Proof (also at
`scan_grid_impl`): an unmoved row sits in its build cell, and an interior cell is not clipped, so the row's world
position lies in the cell rectangle up to two float32 roundings (< 2.4e-4 on this 504 × 384 grid); its exact distance
D to `(f32(x), f32(y))` is then <= thr < (f32(r) + a)(1 - 1e-5) for its addon a >= min addon; the test computes
`dd <= D² (1 + 2^-24)^4` and `rr2 >= (f32(r) + a)² (1 - 2^-24)^3`, and `(1 - 1e-5)² (1 + 2^-24)^4 < (1 - 2^-24)^3`.
NaN / infinite positions clip to border cells; a NaN or -inf addon disables inside cells. Only the slot's own scan
uses the cache (spotter scans and other callers do not); the scan memo is unchanged. The bloon table's cell-sized
types all have `hit_addon` 0 (MOAB / BFB / ZOMG go to the overflow list), so the static bounds equal the per-build
ones in practice.

**Scan equivalence test** (`tests/fast/test_scan_cache.py`). Test hook `BLOONSIM_SCAN_CHECK=<file>` (fs_targeting.cpp,
read once): every cached First / Last scan is run again uncached, plus three random variants (point moved up to 40
units, range 0 / 1 / 300 or scaled 0.1x-3x, First or Last, camo / underground flipped) each with a fresh window and
without one; the counts are written at exit. 16 random boards (6 maps, rounds 6-34, 2-10 towers per field of every
native tower type with random crosspaths / positions / targeting, 0-5 queued sends), 420 ticks each: **74,945 cached
scans, 299,780 cases, 0 mismatches** (before and after the merge of main). `inject:<file>` plants a wrong inside mask
(every interior window cell): 1,426 mismatches in 44,428 cases, so the comparison is not vacuous.

**Throughput** (ticks/s, `Rollout(snapshot).step(1800)` best of 5 / 3, wall = thread CPU here; same cache
`scratch/bench_cache_sim-c9-scan`; digests equal to the gates in every window: park `a26dc0b7b4e25879`, mine
`487d7d1cfa79b59a`, interchange `e8fb3f5f095591dc`, dense `da425c7344df6b67`, zoo `1fba55a1e67cf784`; 0 Python ticks).

| board | 42fae5e (load 8) | + C9-3 (load 8) | + C9-2 (load 9) | merged main + scan (load 2.6) | sim-c9-alloc end, §10.14 (CPU, load 7-9) |
|---|---|---|---|---|---|
| meta r30 park | 49,139 | 49,837 | 51,517 | **53,914** | 52,234 |
| meta r30 mine | 53,313 | 54,112 | 54,379 | **59,151** | 56,921 |
| meta r30 interchange | 51,107 | 52,415 | 55,099 | **56,433** | 54,585 |
| dense (park r28) | 81,414 | 82,976 | 83,379 | **88,813** | 85,314 |
| zoo (r25) | 84,443 | 85,301 | 88,331 | **88,574** | 85,822 |

On the base: C9-3 +1-3 %, C9-2 a further +0.5-5 % (park +3.4 %, interchange +5.1 %, zoo +3.6 %), ~×1.05 together
(mine / dense ×1.02, close to noise at that load). Over the merged wave: 1.10 / 1.11 / 1.10 / 1.09 / 1.05 × the
42fae5e numbers, with the load difference inflating the last column somewhat; the scan part is ~3-4 % above the
c9-alloc end. `Rollout.clone` (ms): before 0.0118 / 0.0224 / 0.0121 / 0.0036 / 0.0033, after the merge 0.0119 /
0.0217 / 0.0125 / 0.0036 / 0.0032 (unchanged; the 88-byte window is copied inline). Profile before (park,
`--profile`): `process_weapon` 141 ns per slot over 54 slots, `find_weapon_target` 89 ns, `select_target` 240 ns over
14.8 real scans, 189 cells / 311 rows / 201 eligibility tests per tick (81 fail the range test). The AFTER profile
build was not run (time); the wave's §5 #4 target (65k at r30) is not reached: ~54-59k.

**Gates.** Per item on the base: 66 of the 67 named zoos strict every tick, 1,800 ticks, every tick native (`group1`
stops at tick 0 on the CobraMonkey spec refusal, as on main); `tests/fast` 323 (C9-3) / 325 (C9-2) passed. At the
branch end: `tests/conformance -m "not slow"` 1,193 passed, 23 xfailed; `tests/ci` 12 passed (fast preset);
`tools/diff_streams.py --preset fast` all 8 streams equal, every fallback known, `known_fallbacks.json` unchanged. After
the merge of main: rebuilt, scan test as above, `tests/fast -m "not slow"` 333 passed, the five digests equal. The slow
all-tower sweep (`test_sweep_native.py -m slow`) was stopped at the coordinator's request after 10 passing towers;
it and `--preset slow` run once on main after the merge.

**Exactness traps.**

- A `WinCache` is geometry only: valid for any grid build, but only for its own (x, y, r, origin) and its Data's
  bloon table (the import resets it). A new caller must pass a cache that belongs to the scan's point, or nullptr.
- The inside skip needs the row's *build* position in an *interior* cell and a clean cell; never use it on a dirty
  cell, the overflow list or a border cell.
- `TowerReads` relies on no slot writing `facing` / `can_target_camo` of a ground tower; a new writer of those keys
  on towers must drop it (or update the struct).

### 10.16 G1 wave result (2026-10-20, coordinator; main after the `sim-c9-scan` merge, ABI 17)

Merged in this wave: `sim-c8-sales`, `sim-c8-towers`, `sim-c9-alloc` (§10.14), `sim-c9-scan` (§10.15), `sim-a0-cpp`
(round-start timer list, `semantics-v1` moved to `450b757`). Gate on the merged main, plain build: `tests/fast` +
`tests/ci` non-slow 386 passed; `tools/diff_streams.py --preset slow` exit 0 (18 streams equal, 100 % native; the only
fallbacks are the known Cobra spec entries); `tests/trace tests/trace_real tests/conformance tests/verify
tests/decision` non-slow 1753 passed, 13 skipped (the pending recording sessions), 21 xfailed (section "G1 status"
of `docs/PLAN_2026-10-19_ACTIONS_AND_TRAINING.md`).

Speed, one core, `Rollout(r30).step(1800)`, best of 3-5, load 2.6 (§10.15 table, merged column): park r30 53.9k,
mine r30 59.2k, interchange r30 56.4k, `dense` 88.8k, zoo 88.6k ticks/s (from 49.1k / 53.3k / 51.1k / 81.4k / 84.4k
at the wave's base `42fae5e`). Round-20 meta boards stay at 91k-105k (§10.11), round 5-12 at 229k-415k.

**Training throughput (the wave's one measurement, the G1 (b) criterion):** `tools/train_smoke.py --matches 128
--workers 16 --rounds 30` (meta vs meta, park / mine / hydro_dam / interchange, decisions every 6 ticks, native
observations, spawn start method), measured with one single-process test suite running alongside:

```
players  workers= 16  wall=   5.82s    22.00 matches/s      672719 ticks/s  mean   30579 ticks /  0.59s per match
```

22.0 matches/s to round 30 on 16 workers (criterion >= 15 met; the players' own `act` remains the larger share of a
pooled match, §10.12). The 100k-at-round-30 target is not met and is deferred (ROADMAP C9, re-decided criterion):
the next engine items are the incremental grid that also drops dead rows from every per-row pass and the one-field
fork for the finders (`C8_C9_PLAN_2026-10-19.md` §2.1), taken up only when a training measurement shows the engine,
not the players, is the limit.

### 10.17 C10-7: native head-wave accessor and `tools/prof_forks.py` (2026-10-22, branch `c10-forks` part 1)

Item C10-7 of `docs/simulator/C10_PLAN_2026-10-21.md` §2.7 on base main 416bd66. Read-only accessor: no pack change,
no state change, ABI 17, no new flags, FMA scan clean. (Sections 10.17-10.21 are numbered in merge order, not by date:
`c10-forks` part 1, `c10-towers`, then `c10-shadow`, `c10-bloons`, `c10-tasks` as they land.)

**What changed.** `Sim.queue_head(side)` (fullsim.cpp, an appended method) returns `(bloonset, remaining_count,
quantity, timer, interval, any_interval_modifier)` of the head wave of the side's send queue, or None: `quantity` is
the send's `SendDef` quantity (None when the bloonset is not a send, as `gd.send` raising `KeyError`), `timer` /
`interval` the stored float32 values, `any_interval_modifier` true when a wave modifier or one of the side's spawn
modifiers has `interval_multiplier != 1.0`. `Rollout.queue_head(side)` (bloonsim/fast/rollout.py) calls it while
native and otherwise reads the same tuple from the Python state (`queue_head_of(ms, side, gd)`, also the reference the
tests compare against). `VulnForker.run_vuln.head_spawned` (bloonsim/decision/vulnfinder.py) reads the head through it
instead of exporting the whole state (`r.state`); `_head_state(tuple)` is the old predicate fed from the tuple
(`_first_spawned`: `remaining_count < quantity`; the prediction: `_ticks_to_first_spawn`'s float32 recurrence on
`timer` / `interval`, skipped under an interval modifier). The kill fork's `income` reaction keeps its export.

**`tools/prof_forks.py`** (Appendix B of the plan as a tool): per round R, 2 recorded meta-vs-meta Park matches, `--n`
positions at R (both sides) replayed, then `run_forks(workers=0)` with the default `KillSpec` / `VulnSpec` (72 kill +
200 vulnerability forks for 8 positions) under exclusive timers. Prints ms per fork (wall and thread CPU), each
bucket's share, state exports per fork by fork kind, native step calls per fork, ticks per call, native ticks/s, and
`os.getloadavg()` per run. `--head export|native|ab`: `export` reads the head from the exported state (the pre-C10-7
cost), `ab` alternates export / native `--reps` times per round under the same load and compares the records field by
field outside the volatile fields. `--cprofile` adds a cProfile pass of the last round.

**Numbers** (`tools/prof_forks.py --rounds 13,26 --n 8`, plain build, in process; best of 2; wall = thread CPU within
0.1 ms here):

| | before: base 416bd66 (load 7.3-7.9) | after `--head ab`: export (load 5.3-6.0) | after: native accessor (load 5.4-6.0) |
|---|---|---|---|
| r13 ms per fork (272 forks, 2 223 ticks per fork) | 13.79 | 13.74 | **13.42** (-2.7 %) |
| r13 state exports per fork | 1.56 (424, all vuln) | 1.56 | **0** |
| r13 `bridge.export_into` share | 2.0 % | 1.9 % | 0 |
| r26 ms per fork (272 forks, 3 069 ticks per fork) | 37.33 | 37.07 | **34.98** (-6.3 %) |
| r26 state exports per fork | 7.59 (2 064, all vuln) | 7.59 | **0** |
| r26 `bridge.export_into` share | 5.3 % | 5.3 % | 0 |
| r26 native `Sim.step` share | 92.1 % | 92.2 % | 97.8 % |

The saving equals the export's share (0.28 ms at r13, 1.98 ms at r26 per fork, as the plan estimated); the 424 /
2 064 accessor calls cost 0.001-0.002 ms per fork in total. No kill-fork export occurred on this bench (the plan's 8
`income` exports per 272 forks came from other positions). Records: `--head ab` reports **records export == native
at both rounds (272 of 272 equal)**; verdicts r13 held 256 / broken 12 / kill 2 / unresolved 2, r26 held 261 / kill 6 /
unresolved 4 / broken 1 in every run, as before.

**Equality test** (`tests/decision/test_vulnfinder.py::test_queue_head_accessor_equals_export`): the B3 boards
(`base`, `rhs`, `farms`: every single reaction and none on each board's named plan, and the no-reaction fork of the
first 8 lattice plans; 34 forks). At every head read (44: 22 spawned, 22 predicted) and at every step boundary with a
non-empty queue on either side (1 118, 582 with an unspawned head; each decision tick is a step boundary) the
accessor's tuple equals `queue_head_of(export)` and `_head_state` equals the pre-C10-7 exported-state predicate; the
fork outcomes with the accessor equal those reading the head from the export. Not vacuous: planted wrong tuples
(remaining count on the other side of the quantity; timer two intervals early) disagree at every read, and a planted
accessor that reports the head never spawned changes fork outcomes.

**Gates.** `tools/build_core.py --only full`: FMA check ok, ABI 17, toolchain pinned. `tests/fast tests/conformance
tests/decision -m "not slow"`: **1 867 passed, 255 deselected, 21 xfailed** (51 min at load 5-7), including the
`test_declog.py` B3 fixtures replayed byte-equal; `tests/conformance/golden_digests.json` and `actions_digests.json`
untouched.

**Exactness traps.**

- The accessor mirrors `queue_head_of` field by field; a new field the head predicate reads (e.g. a new modifier kind
  that changes the spawn interval) must be added to both, and to `_head_state`.
- `any_interval_modifier` tests the multipliers as stored (double compare with 1.0), the same test as the Python code
  on the export (`float(m.interval_multiplier) != 1.0`); the bridge exports the multipliers unchanged.
### 10.18 C10-5 weapon-slot overhead II (2026-10-21, branch `c10-towers`)

Item C10-5 of `docs/simulator/C10_PLAN_2026-10-21.md` §2.5 on base main 4531b29. Internal state only: no pack change,
ABI 17, no new flags, FMA scan clean, `fs_io.cpp` / `fs_actions.cpp` / `fs_modifiers.cpp` untouched.

**Step 0: the sample** (`tools/build_core.py --only full --sample`, the SIGPROF sampler of §10.13; macOS delivers
ITIMER_PROF at ~115 Hz whatever rate is asked, so the sample ran 1,500 × 1,800 ticks at park r20 (2,908 samples)
and 1,000 × 1,171 ticks at park r30 (3,028 samples); load 9-16). The slot functions were marked `FS_SPLIT` (out of
line in the sample build only, empty in the release build) so they get their own rows; that inflates their self time
by the call overhead, so the shares below are upper bounds. Self time of the weapon-slot path outside the scans,
share of all samples (r20 / r30):

| function (self) | r20 | r30 | where it goes (disassembly of the hot offsets) |
|---|---|---|---|
| `process_weapon_inner` | 2.9 % | 1.9 % | about a third is the inlined `row_of(ws.target)` binary search after the scan (and again in `rotate_to_face_target` / `weapon_sprite_draw`); the IDLE branch's `contains(disabled_on_modes)` is a `wmemchr` libc call even on an empty list |
| `find_weapon_target` | 1.9 % | 0.8 % | loads: the WeaponSpec, the intern-table string of `t.targeting` (default mode) per slot |
| `store_can_fire` (fs_projectiles.cpp) | 1.8 % | 0.9 % | the Bloonchipper store: two `row_of` per stored bloon per tick; **not in this row** (see "Left") |
| `select_target` (the memo) | 1.6 % | 0.9 % | the key compare; 12.5 real scans per tick at r20 for 12 towers, 14.8 at r30 for 14 targeting towers |
| `process_towers` | 1.2 % | 0.8 % | two linear `side.tower(id)` walks over the tower deque (600-byte stride) per tower, the `flags["sold"]` scan |
| `process_tower` | 1.1 % | 0.9 % | the `flags["facing"]` scan, the slot loop |
| `Scratch<i64>` leases (all callers) | 0.8 % | 0.3 % | among them one thread-local lease per tower (`process_tower`'s slot list) |
| `weapon_camo`, `runnable_slots_into`, `rotate_to_face_target`, `weapon_sprite_draw`, `sub_pending`, `weapon_range`, `effective_cooldown` | 0.2-1.1 % each | 0.2-0.5 % each | call overhead of the sample build mostly; `mod_flag` / `mod_value` return at the `empty()` test |

Facts the sample and a state dump of the six meta boards (park / mine / interchange r20 and r30, +600 ticks) showed,
which decide the plan's list: **every tower's modifier stack is empty** (Wizards, Bloonchippers, Banana Farms, no
Village, no Tower Boost in the snapshots); tower flags hold **2-4 keys** (`has_aura`, `rot_game`, `rotation_deg`,
`can_rotate`), not the 10-15 assumed; the scan memo already answers every repeated question inside a tower (about
one real scan per targeting tower; two towers can never ask the same question since their positions differ).

**Built** (in the order the sample ranks them):

- **Target row hint** (`WeaponSt::trow`, `fs_weapons.cpp target_row`): `row_of(ws.target)` after the scan, in
  `rotate_to_face_target` and in `weapon_sprite_draw` first checks the row where the slot last found its target
  (`h < n`, `id[h] == target`, not purged) and only then runs the binary search. Exact: bloon ids are unique and
  ascending, so a row holding the id is the row the lower bound finds, and `row_of`'s purged test is repeated; a
  failed check falls back to `row_of`. The hint survives ticks (a target usually keeps its row until a compaction),
  is copied by a clone and needs no reset at the import (any value is safe). `fire()` keeps its own `row_of` (not in
  this branch's functions).
- **One scratch lease per phase** for the runnable slots: `process_towers` leases the buffer once and passes it to
  `process_tower` (which `runnable_slots_into` clears per tower), instead of a thread-local lease per tower.
- **Tower position hint** in `process_towers`: the ids were collected in deque order, so the next tower is tried at
  one past the last one found before the linear search. Exact: tower ids are unique in a side (the reference's dict
  keys), so the tower at the hinted position with the id is the one `side.tower(id)` returns; after a removal the hint
  misses and the search runs as before.
- **`disabled_on_modes` empty test** before `contains` (IDLE begin and the cooldown end): same predicate.
- **Default targeting mode once per tower** (`TowerReads::targ / mode`): `t.targeting` names a non-empty string or
  "First", a pure function of `t.targeting`, cached with the value it was computed for.

**Dropped, with the reason:**

- **`Tower::flag_sold`** (the plan's first item): the per-tower `dget(flags, "sold")` scans 2-4 keys (~0.3 % at r20),
  and `sold` has three writers (`fs_actions.cpp` SellTower, `fs_aircraft.cpp` sub-tower removal, `fs_tasks.cpp`
  Sacrifice) plus the import, two of them outside this branch's files: a missed writer would keep a sold tower alive.
  Not worth the risk for ~0.03 µs.
- **`rotate_to_face_target` slot indices**: after the row hint its self time is 0.2-0.4 %, most of it the two
  `atan2`; the three dict scans run on 3-4 keys on WINDUP ticks only.
- **ModList version + per-slot cooldown / delay / range cache**: the stacks are empty on every meta board, so
  `mod_value` returns `base` after one `empty()` test and the cache would save nothing (the plan's skip condition).
  The cooldown-under-boost test was written anyway: it pins the per-tick re-evaluation any later cache must keep.
- **4-entry scan memo**: the 1-entry memo already leaves about one real scan per targeting tower per tick; the
  questions of different towers never match, so more entries cannot hit.

**Before / after.**

Thread CPU time, alternating A/B (copied `_cfull` modules of the base and the branch, each loaded in its own
subprocess, 4 alternating rounds × 3 windows of 1,800 ticks, best per build; load 7.7-10.2), ticks/s:

| board | base 4531b29 | c10-towers | × |
|---|---|---|---|
| park r30 | 54,729 | 56,020 | 1.024 |
| mine r30 | 57,715 | 58,334 | 1.011 |
| interchange r30 | 55,525 | 55,758 | 1.004 |
| park r20 | 143,545 | 151,946 | 1.059 (one window; the per-round pairs are +1-2 %) |
| mine r20 | 135,785 | 135,694 | 1.00 |
| interchange r20 | 133,063 | 134,204 | 1.009 |
| dense / zoo | 87,458 / 87,806 | 87,570 / 87,277 | 1.00 / 0.99 |

Read per round, the branch is ahead by ~1-2 % on the meta boards in almost every pair, about 0.1-0.3 µs per tick:
the low end of the plan's -0.4 to -0.8 µs (r20) / -0.5 to -1.0 µs (r30), because the two items with the largest
estimates (mods cache, sold mirror) have nothing to save on these boards. `tools/prof_boards.py` (plain, best of 3,
wall = thread CPU) before (load 12.3) / after (load 8.9): park r30 52.1k / 52.7k, mine r30 57.7k / 57.7k,
interchange r30 54.1k / 55.5k, dense 86.0k / 88.2k, zoo 85.7k / 87.3k; r20 before (load 12.1) 141.0k / 132.5k /
131.9k. `bench_sim.py training` before (fresh cache `scratch/bench_cache_c10-towers`, load ~10): step r20
138.1k / 131.6k / 127.6k, r30 51.7k / 55.7k / 53.6k (park / mine / interchange), dense 84.2k, zoo 82.8k.
`Rollout.clone` unchanged (park r30 0.0122 → 0.0125 ms, mine 0.0250 → 0.0229, dense 0.0037 → 0.0038).
Sample after (park r20, 2,099 samples): `find_weapon_target` self 1.9 % → 1.2 %, `process_towers` 1.2 % → 1.0 %,
`Scratch<i64>` 0.8 % → 0.6 %; `process_weapon_inner` 2.9 % → 3.3 % (it now holds the inlined hint; the binary search
still runs when the target changes). Digests equal in every window of every build: park / mine / interchange r20
`864e829e577902e1` / `2b9fee96070e6849` / `f2572ed1a0c5f08f`, r30 `a26dc0b7b4e25879` / `487d7d1cfa79b59a` /
`e8fb3f5f095591dc`, dense `da425c7344df6b67`, zoo `1fba55a1e67cf784`; 0 Python ticks. The profile-build "after"
tables were not run (the profile rows before: park r20 `process_weapon` 114 ns × 40 slots, `find_weapon_target`
67 ns, 12.47 real scans; park r30 141 ns × 54, 88 ns, 14.82 real scans).

**Gates.** All 69 named zoos of `--list-zoos` (the list has grown from 67) with `--strict --every 1 --ticks 1800`:
68 equal with every tick native, `group1` stops at tick 0 on the Cobra spec refusal as on main; `tests/fast` +
`tests/conformance -m "not slow"` 1,568 passed, 21 xfailed (`golden_digests.json` untouched); `tests/ci` +
`tests/decision -m "not slow"` 283 passed; `tools/diff_streams.py --preset fast` 8 streams equal, every fallback
known, exit 0; the new `test_tower_boost_shortens_running_cooldown` (Dart cooldown 0.75 s → 0.417 s under the boost,
exit at tick 91 instead of 111, native = reference every tick); the slow native sweeps `test_sweep_native.py` +
`test_modifiers_native.py` + `test_scan_cache.py -m slow` 31 passed (3 h 28 min under load).

**Exactness traps.**

- A row hint is only a guess: every use must check `id[h] == target` *and* `!purged[h]` (a purged row keeps its id
  until the real compaction, and `row_of` reports it absent). Never use the hint to skip the alive / popped tests that
  follow it.
- The tower position hint relies on unique tower ids per side; a future change that lets two entries of
  `side.towers` share an id must drop it.
- The hoisted slot buffer is valid only because `process_tower` is called from the `process_towers` loop alone and
  nothing in a slot writes it; a new caller of `process_tower` must lease its own.
- `TowerReads::mode` is keyed by `t.targeting`; reading `tr->mode` without comparing `tr->targ` would miss a
  targeting change made by a slot of the same tower.

**Left (outside this row).** `store_can_fire` (`fs_projectiles.cpp`) is now the largest single slot cost outside the
scans (1.5 % at r20 after this branch): it walks the Bloonchipper's store with two `row_of` per stored bloon every
tick. `sub_pending` / `sub_tap_to_idle` (`fs_subtowers.cpp`) are out-of-line calls per tower / per COOLDOWN slot.
The remaining slot time is spread over loads of the WeaponSpec, Tower and WeaponSt records (no function above 1.5 %).

### 10.19 C10-1: the shadow attacker field (one-field fork) (2026-10-21, branch `c10-shadow`)

Slow native sweeps (done-when (d), run after the section below was written): `pytest -m slow` on `test_full_tick`,
`test_core_diff`, `test_sweep_native`, `test_subtowers_native`, `test_aircraft_native`: 80 passed, 46 skipped (the
core_diff tower-zoo cases, as on main), 0 failed, 4 h 16 min under load.

Item C10-1 of `docs/simulator/C10_PLAN_2026-10-21.md` §2.1 on base main `4531b29`: the engine and the Rollout API of
the one-field fork. The forkers are not wired (C10-1b, `c10-forks`); without a shadow (the default everywhere) no
value changes. No pack change, ABI 17, no new flags, FMA scan clean.

**Step 0 (go / no-go).** FS_PROFILE per-slot accumulators (`fs_prof.h` `slot_field_ns` / `slot_rest_ns` / `tick_ns`,
read directly, so the `--sample` build without scope timers has them; `_cfull.prof_slots()`) and the §1.4 /
Appendix B fork job in process (Park, 8 positions per round, both default specs, 272 forks per round;
`forkpool.run_job` wrapped to charge each fork's slot times to its attacker), `--sample` build, load 11.3:

| share of fork wall | round 13 (14.15 ms / fork, 2 223 ticks) | round 26 (38.18 ms / fork, 3 069 ticks) |
|---|---|---|
| `step_tick` | 94.7 % | 91.8 % |
| **attacker field** (BLOONS .. CLEAN_TARGETS of S: what a shadow fork skips) | **36.6 %** (kill 40.9, vuln 35.0) | **41.5 %** (kill 46.0, vuln 38.9) |
| attacker REST (profile, round end, income: still run) | 0.5 % | 0.3 % |
| defender field + REST | 56.1 % | 49.3 % |
| shared phases (APPLY, NETWORK, ROUND_TIMERS, END_CHECK) | 1.4 % | 0.8 % |

Above the 25 % gate: go (the ticks per round, 604 773 / 834 755, reproduce §1.4).

**What changed** (C10_PLAN §2.1 steps 1-6; `fs.h` `ShadowRef`, `ShadowBad`, `State` fields appended):

- *Reference* (`Sim.record_reference(S)` on the no-rush baseline, a two-field fork): base `state_hash`, `t0`; every
  `start_round` as (round, tick) with S's reseed draw count (`reseed_all_towers_impl` counts it); every
  `complete_round(S)` as (round, tick); `Sim.reference()` adds `t_end` = the current tick and a `taint` (an action of
  S other than a send / Bloon Boost, or an accepted send / Bloon Boost of the defender, in the recording fork: its S
  field is not every fork's; `set_shadow` refuses it, REF). Recording is passive (`test_reference_is_passive`).
- *Shadow* (`Sim.set_shadow(S, ref)` on a fresh clone of the base): `step_tick` skips BLOONS .. CLEAN_TARGETS of S and
  keeps its profile, round-end check (now the oracle) and income; `start_round` skips S's round-start hooks,
  `complete_round` S's round-end hooks (A3). In step with the reference (every start so far equal), the oracle runs
  `complete_round(S)` at the reference's completion ticks, at the same point of the tick. A start that differs, or a
  reference start the fork does not make, takes the fork off the reference: after a start S cannot complete before
  `deadline = start + max over S's fresh natural waves of wave_remaining_ticks`, and the tick `deadline - 1` (the last
  spawn's tick: AIRCRAFT could pop that bloon in its spawn tick) sets ROUND; a missed start sets ROUND at once unless
  S had already completed its round. In step, a tick at or past `t_end` sets REF_END.
- *Reseed* (S host): in step, S's draws come from the reference; off it, from the frozen field when S's tower set
  cannot change without an action of S (`sh_static`: no aircraft / sub-towers / children / lifetimes / pending joins,
  no CreateTower or LaunchAircraft in any of S's trees), else RESEED when the defender has towers. S guest: its draws
  come after the defender's and are skipped.
- *Marks* (`fs_match.cpp`): CASH (a purchase of S refused for cash, unless `sh_cash_exact`: S's field pays nothing
  without an action of S: no IncomeChange, no AutoCollect / GivesCashWhenExpired collectable, no collector together
  with collectables), L_SEND, L_BOOST, S_ACTION (any action of S but SendBloons / a Bloon-category power), NEW_ID (a
  defender action naming a tower id >= `next_id` at `set_shadow`, at apply and at `Rollout.submit`), L_FOREIGN (a
  defender action naming a tower of S: its reject reason reads S's tower list), PYTHON (a due action needs Python).
  `Sim.step` returns code 4 after the tick that set one; `Rollout.stopped = "shadow:<reason>"`, a further `step`
  raises `ShadowInvalid`.
- *Refusals* (`set_shadow`, ValueError `"CODE: why"`; `Rollout.shadow` raises `ShadowRefused(.reason)`): STATE,
  REF, HASH (not the reference's base, or not at `t0`), ALIVE (S's lives < 10^8), POWER (a loadout power outside
  Bloon Boost / Tower Boost / Red Hot Spikes, a sabotage / economy power task, another power's spawn modifier or
  message, a cost / eco multiplier key in S's spawn modifiers), ECO (an S tree that can lower S's cash or income: the
  cash argument needs shadow cash <= two-field cash), STATIC (a BoostReducer or Monkey Town candidate on a field whose
  tower set can change: `send_unlock_reducers` / `owns_monkey_town` would differ).

**Why the record is exact** (C10_PLAN §2.1 (i)-(iv), with the audits below). L's field is advanced by slot L's phases,
which read side L, player L, the shared round state, the messages to L, the global id / seq counters and L's RNG
names; none depends on S's field except through round starts, S's accepted purchases and S's reseed count (A2). S's
field is a deterministic function of the base and of the round starts (it reads nothing of L but L's sends and Bloon
Boosts, which are marked; A2), so in step S's completions are the reference's (induction over the starts) and every
start is exact; off the reference S cannot complete before the deadline. S's purchases are accepted identically
(shadow cash <= two-field cash, equal under `sh_cash_exact`; queue / lock / readiness read exact state). The match
cannot end through S (kept alive). Hence every quantity the fork loops read of L is equal at every step boundary, up
to the relabelling of ids created inside the fork (A1); an action naming such an id is NEW_ID.

**Audit A1 — ids and `net_seq`** (every use in `bloonsim/cpp/full`; a shadow fork allocates no ids or seqs for S's
field, so L's are a monotone relabelling of the two-field ones):

- equality only: `Side::tower(id)`, `task_by_id`, `Bloons::row_of` (a lower bound over one side's ids, appended in
  increasing order in both runs), status `source_tower`, `homing` keys, hit rings, `air_on_bloon_upgraded`;
- order within one side: spotters by (d2, id) (`fs_weapons.cpp` find_weapon_target), modifier stacks by (level, iid)
  (`fs_modifiers.cpp` insert_mod / aura rebuild), `m.id >= first_id` with `first_id = next_id` at an upgrade's start
  (`fs_modifiers.cpp`: "created during this action", a relabelling-invariant set), sparse-dict stamps (process-global
  `g_stamp`, insertion order per side), the network list by (deliver_at, seq) (`fs_match.cpp` post);
- no arithmetic on ids or seqs (grep of `id [-+*^&|%]`: none), no RNG seeded by an id (tower seeds come from the
  per-side `side<i>.clock_seed` stream and the Lehmer reseed), no id-keyed hash container;
- not exact under relabelling, by design: `state_hash` (hashes ids) and the observation's id-indexed vectors
  (`fs_obs.cpp`); both raise on a shadow fork. `test_fingerprint_sensitivity` steps a copy with `next_id` + 1000:
  equal `side_fingerprint` at every 100 ticks, different `state_hash`.

**Audit A2 — reads of the other slot from per-slot code** (grep of `1 - `, `sides[0|1]`, `players[0|1]`, loops over
both sides / players): `do_send` (`queued_against`: L's queue and S's in-flight sends; `owns_monkey_town`,
`pw_send_cost_mult`, `pw_send_eco`, `send_unlock_reducers`: S's own state, covered by STATIC / POWER), `do_power`
(S's trackers, exact), `bloon_boost_arrival` (the target side), `deliver_messages` (the receiver's synced cash /
income / lives: observation only, plus `fs_powers.cpp` `_mirror_income` of a non-Boost power), `find_tower`'s reject
reason (L_FOREIGN), `check_match_end` (both players' game_over: S never dies), `any_towers` (only gates a reseed that
touches no defender tower when L has none), `apply_cursor` (per side), `fs_powers.cpp` (non-Boost powers only:
refused), `fs_obs.cpp` (observation: raises). Nothing in BLOONS / TASKS / TOWERS / SPAWNING / AIRCRAFT reads the other
side. S's cash comes from field collectables / banks / IncomeChange only (Battles pays nothing per pop; the writers
of `Player::cash` / `income`: `fs_collectables.cpp`, `fs_actions.cpp` sale, `fs_match.cpp`, `fs_powers.cpp`).

**Audit A3 — the round hooks of S** (`weapons_on_round_start`: bank interest to S's bank balance, `fire_on_round_start`
on S's side, `reset_for_round`; `tasks_on_round_end`: S's tasks; `reset_pattern_on_round_end`: S's round slot): no
effect outside side S and player S except ids / seqs (A1) and events; they are skipped for the shadowed slot.

**Tests** (`tests/fast/test_shadow_fork.py`, 11 tests, ~7 s): (1) 48 cases on 12 replayed meta positions (rounds 13 /
22 / 26, S = host and guest, with and without a defender upgrade; the reference is the no-rush baseline, the truth a
two-field fork with a seeded attacker stream of 8 sends and a Bloon Boost): every tick `side_fingerprint(L)`, tick,
over, lives, cash, income, queue, in-flight sends, sent bloons and action results equal: **40 of 48 valid (83 %, 17
of them off the reference), fallbacks ROUND 6, CASH 2**; (2) planted CASH (a Monkey Farmer board: the two-field fork
buys the second send, the shadow stops at that tick; a meta board without field cash: no fallback), L_SEND (and
`ShadowInvalid` after it), S_ACTION, REF_END (601 ticks for a 600-tick reference), NEW_ID at the stamp and at apply,
RESEED (S host with Heli Pilots off the reference; the static board stays valid), refusals HASH / STATE / REF /
ALIVE / POWER; (3) the deadline pinned: zoo r25, the defender sells half its towers in the fork, the reference start
at 2578 is missed (S had completed), the fork's start at 2686 gives `deadline = 2686 + 846`; the shadow stops at
3531 = deadline - 1 and the two-field attacker completes that round at 3772; (4) a one-ulp distance change changes
the fingerprint, an id relabelling does not; (5) a clone of a shadow fork stays a shadow fork and equal; digest /
state_hash / observe (both players) / invalidate raise.

**Speed** (plain build, scratch script on the `scratch/bench_cache_c10-shadow` r30 snapshots, `prepare_fork` with
both kept alive, 1 800 ticks, best of 5 alternating two-field / shadow, load 6.6): µs per tick two-field / shadowed

| board | S = 0 (host) | S = 1 (guest) |
|---|---|---|
| park r30 | 18.02 / 8.79 (x0.488) | 18.03 / 8.69 (x0.482) |
| mine r30 | 17.34 / 9.24 (x0.533) | 17.34 / 7.50 (x0.432) |
| interchange r30 | 18.32 / 9.35 (x0.510) | 18.18 / 8.37 (x0.460) |

thread CPU equal to wall within 0.01 µs. `set_shadow` 0.04-0.09 ms (the guard walk over S's trees), a shadow fork's
`clone` 0.007-0.018 ms (vs 0.012-0.023 two-field: S's field is still copied, its state is just not advanced). These
are both-meta-board ticks; in a finder fork the defender also carries the rush, so the fork-level ratio follows the
step-0 share: x0.59-0.63 engine time per valid fork (r13 / r26), x1.3-1.6 forks/s with the valid rate of the forker.

**Gates** (C10_PLAN §3 common done-when, shadow off): (a) 69 zoo names through `tools/diff_engines.py --strict --every
1 --ticks 1800`: NO DIVERGENCE on all, `group1` rc 3 at tick 0 (the Cobra refusal, as on main); (b) `tests/fast` 348
passed / 264 skipped, `tests/conformance tests/decision -m "not slow"` 1 458 passed / 21 xfailed, goldens untouched,
`tools/diff_streams.py --preset fast` exit 0 (8 streams equal, fallbacks all known), `tests/ci` 18 passed; (c)
`prof_boards.py` (load 7.5-7.9, alternating branch / main build on the same cache, best of 3, every window agreeing):

| board | branch ticks/s | main ticks/s | digest |
|---|---|---|---|
| park r30 | 52 265 | 52 692 | `a26dc0b7b4e25879` (= §1.2) |
| mine r30 | 57 194 | 56 860 | `487d7d1cfa79b59a` (= §1.2) |
| interchange r30 | 54 551 | 54 042 | `e8fb3f5f095591dc` (= §1.2) |
| `dense` r28 / zoo r25 | 85 464 / 86 951 | 85 549 / 85 470 | `da425c7344df6b67` / `1fba55a1e67cf784` (= §1.2) |
| park / mine / interchange r20 | 141 859 / 134 035 / 133 689 | 141 513 / 132 720 / 131 733 | `4ea50972630b6600` / `51790626ce0477ed` / `eaa85d6881602e7c` |

The r20 digests equal main's but not the values recorded in C10_PLAN §1.2 (`864e829e…` / `2b9fee96…` / `f2572ed1…`);
main regenerating the r20 snapshots into its own fresh cache gives the same `4ea50972…` / `51790626…` / `eaa85d68…`,
so the §1.2 r20 row does not reproduce on main and is not a change of this branch (the snapshot ticks 22703 / 23469 /
22469 and tower counts agree). Clone unchanged (0.0125 / 0.0231 / 0.0126 ms r30 both builds). (e) ABI 17,
`toolchain == "pinned"`, plain build.

**The contract for `c10-forks`** (`bloonsim/fast/rollout.py`): `Rollout.record_reference(slot)` on a fresh clone of the
base (before any submit; native); `Rollout.reference() -> ShadowRef | None` (a NamedTuple `(version, slot,
base_hash, t0, t_end, starts, completions, draws, taint)`, picklable; None when the fork left the C++ engine);
`Rollout.shadow(slot, ref)` on a fresh clone of the same base, raising `ShadowRefused` (a ValueError, `.reason`) when
refused; then step as usual: `stopped == "shadow:<REASON>"` (`SHADOW_REASONS`) means discard the fork and run it
again from a fresh clone on both fields, and any further `step` raises `ShadowInvalid`. `clone()` keeps the shadow
(the kill `income` lookahead sub-forks). A shadow fork's `state` export is valid for the defender's side and player
only; `outcome()` and `StopWhen` conditions on the attacker's lives are not exact; `digest`, `state_hash`,
`observe`, `invalidate` raise.

**Exactness traps.**

- A reference is only valid for forks of the same base whose attacker field evolves as the reference's: the recording
  fork must not have attacker tower actions / powers or defender sends / Bloon Boosts (the `taint`); any later fork
  that has them stops (S_ACTION, L_SEND, L_BOOST).
- A new coupling between the fields (a read of the other side from per-slot code, an id used as a number, a new
  field cash source, a power outside Boosts Only made native) must become a `set_shadow` guard or a ShadowBad reason
  here, never a silent case; `test_shadow_equals_two_field` (per-tick fingerprint) is the net.
- `side_fingerprint` leaves ids out on purpose; compare `state_hash` only between two-field forks.

**Live finding (coordinator, 2026-10-22, after `c10-forks` part 2 merged the wiring).** `fork_shadow=1` is inert on
the worker pool, which is the deployed configuration: the mine real-time replay (8 workers, deferred thinks,
`--preset default,fork_shadow=1`) reports `pool.shadow_forks` 0 and no fallbacks, i.e. no fork ever asked for a
shadow; the 4000-tick lockstep check says the same. Cause: with `fork_lookahead` > 0 the vulnerability finder
prefetches the plans' forks together with the no-rush baseline (`vulnfinder.find_vulnerabilities`, "the plans'
forks start meanwhile"), so no plan job carries the baseline's `ShadowRef` (records are cached by key, which the
reference is not part of), and every plan runs on both fields. The part-2 numbers (x0.88 engine time per fork at
r13, 58 % valid) were measured in process (`tools/prof_forks.py`, `workers=0`), where the baseline's record is
consumed before the plans fork. Making the baseline its own phase on the pool would serialise one fork (10-40 ms)
per think for the engine saving above; not done this wave (the option stays off, as merged; `tests/decision/
test_shadow_forks.py` keeps the pool path byte-equal). The think-latency finding of
`docs/live/results/g3_w1w2_2026-10-22.md` §5 is therefore closed by the modelled-latency change, not by C10.

### 10.20 C10 wave: live-row list and incremental grid (2026-10-21, branch `c10-bloons`)

Items C10-2 (with C10-4 folded in) and C10-3 of `docs/simulator/C10_PLAN_2026-10-21.md` §2.3 / §2.4, on base main
4531b29 (numbered 10.20 after the plan's merge order: towers, shadow, forks, bloons, tasks). Internal state only: no
pack change, ABI 17, no new flags, FMA scan clean, `bloonsim/cpp/TOOLCHAIN.json` untouched.

**C10-2 live-row list** (bdd5428; `fs.h Bloons::live`, `fs_bloons.cpp`, `fs_targeting.cpp`, `fs_io.cpp`, `fs_obs.cpp`).
`Bloons::live` holds the ascending indices of the non-purged rows: appended by `fill_row` (every spawn, pop child and
regrow row goes through it), stable-filtered by `purge_dead` (one branch-free pass over the list writes the rows that
stay live back in place and the fresh dead rows to a second list), rebuilt by `compact` and by the import. The BLOONS
pre-move pass, the move, the regrow / todo pass, `build_grid` (its kept-row list), `bloons_to`'s gather and
`bloon_views` walk it instead of `[0, n)`. **C10-4:** the six per-tick scratch columns (`stop`, `due`, `has_s`,
`factor`, `rate`, `s_over`) became an ascending list of the status pass's results; the move and the regrow pass take
them by a two-pointer merge (a row without an entry has the old column defaults: factor 1, no override, stop 0, rate 1),
and `due` travels with the todo entry. **Threshold:** the real compaction runs past half the table or 256 purged rows
(C9-1: a quarter or 64). Measured with C10-2 alone (thread CPU, alternating, 4 + 6 runs at load 8-9): quarter / 64,
half / 64, half / 128 and half / 256 all within +-3 % of each other, 256 best or tied in the second window; with C10-3
in place half / 64 and half / 256 are indistinguishable again (final A/B below). 256 is kept: a compaction starts a new
row space, which forces a full grid build, so fewer compactions mean more incremental builds.

**C10-3 incremental grid** (c449e09; `fs.h Grid::inc_ok / row_epoch`, `Bloons::row_epoch`, `fs_targeting.cpp
build_grid_impl`). The previous build's order (`rows`, `keys`, `cell_start`, `rkey`) is the next build's starting
point when it had a cell table over the same row space (`Bloons::row_epoch`, a fresh value from a global counter at
every compaction and import; rows are only appended in between; a clone copies grid and epoch together). The key pass
also finds the arrivals (rows new since the previous build, rows keyed to another cell); the merge walks the previous
grid in order, drops the leavers (purged since, moved away) and inserts every emitted row into its cell's tail by
(packed key, row), the full build's strict total order, keeping the last emitted row in registers and the packed keys
in grid order so an in-order cell costs one comparison per row; `cell_start` is the previous table plus per-cell
differences (one running sum from the lowest changed cell); `rkey` is updated in place for the movers, the new rows and
the newly purged rows (overflow key, as the full build gives a purged row). Fallbacks to the full order: movers above a
quarter of the rows (about 15 % of the table builds on the r20 / r30 boards, 2.6 % on the zoos), more than 4 shifts per
row, an unpacked key, a small field (no table), and a count guard that cannot fire while the invariants hold. The full
path got two exact speedups of its own: its per-row work arrays are per-thread buffers that only grow (no zero fill
per build), and its small-cell insertion sort compares packed keys placed alongside the rows (sequential loads instead
of a reload through the row index). Measured on the way (temporary in-function timers, park r30, ns per build):
the first incremental version (separate arrival, merge, repair and event passes) cost as much as the counting sort it
replaced (merge 575 + repair / cell_start 758 vs counting sort 386 + cell sorts 950); the fused, register-carried
version above is what made it pay.

**Self-check** (`BLOONSIM_GRID_CHECK=<file>`, read once; one static-bool test per build in the plain build): every
incremental build is followed by a full build of the same table into a scratch grid, compared field by field (`rows`,
`keys`, `cell_start`, `rec` with floats by their bits, `rkey`, `max_addon`, `n`); the live-row list is checked against
the purge marks at the end of every BLOONS phase. `tests/fast/test_grid_incremental.py`: every named zoo 1,800 ticks
**121,573 incremental builds, 0 mismatches** (244,800 live-list checks, 0 bad); `dense` + the bench zoo 5,171, 0; the six
r20 / r30 meta boards (`-m slow`) 4,426, 0, digests equal in check mode; `inject:` (the in-cell repair skipped) **451
mismatches in 475 builds**, so the comparison is not vacuous. `tests/fast/test_lazy_compaction.py` adds the status-row
merge on the Ice / Glue / Sub zoos with purged rows (digest-equal to Python every 10 ticks; `ice_viral` interleaves
moves and status ticks) and the live-list hook run (purged rows past the old quarter rule on some tick).

**Profile build, µs per tick** (FS_PROFILE timers; "off" = the final code with the incremental order switched off, run
back to back with "on" at load ~11; base = C10 plan §1.3, other session, load 7.3-7.7):

| row | park r30 | mine r30 | inter. r30 | dense | zoo | park r20 | mine r20 | inter. r20 |
|---|---|---|---|---|---|---|---|---|
| build_grid, base (§1.3) | 3.32 | 2.23 | 2.28 | | | 0.74 | 0.87 | 0.97 |
| build_grid, C10-2 only | 3.32 | 2.19 | 2.31 | 2.24 | 2.55 | | | |
| build_grid, final, incremental off | 3.01 | 2.03 | 2.11 | 2.07 | 2.33 | | | |
| build_grid, final | **2.65** | **1.85** | **1.97** | **1.82** | **1.95** | **0.63** | **0.73** | **0.85** |
| BLOONS, base / final | 10.09 / 9.12 | 8.23 / 7.52 | 8.16 / 7.47 | | | 2.58 / 2.27 | 3.15 / 2.78 | 3.32 / 3.00 |
| bloon compaction, base / final | 0.52 / 0.34 | 0.53 / 0.34 | 0.58 / 0.38 | | | 0.19 / 0.12 | 0.21 / 0.12 | 0.18 / 0.11 |
| bloon move, base / final | 1.96 / 1.95 | 1.35 / 1.37 | 1.80 / 1.83 | | | 0.28 / 0.27 | 0.38 / 0.39 | 0.54 / 0.52 |
| untimed BLOONS passes, base / final | 2.01 / 1.84 | 1.80 / 1.58 | 1.52 / 1.29 | | | | | |

The move kernel itself did not change (the status merge costs what the column reads cost); the grid build fell 20 %
at park r30 (17 % at mine, 14 % at interchange, 12-16 % at r20), the compaction a third, the untimed passes ~0.2 µs.

**Throughput, thread CPU, ticks/s** (alternating subprocesses per copied module, 1,800 ticks per board, best of 3
windows x 6 runs, load 7.4-7.7; digests equal in every window of every module):

| board | base 4531b29 | C10-2 (bdd5428) | final, threshold 64 | **final (c449e09)** | x |
|---|---|---|---|---|---|
| meta r30 park | 52,863 | 53,723 | 55,242 | **55,493** | 1.050 |
| meta r30 mine | 57,676 | 58,518 | 59,704 | **59,716** | 1.035 |
| meta r30 interchange | 55,425 | 58,936 | 57,178 | **57,036** | 1.029 |
| meta r20 park | 150,167 | 154,372 | 148,019 | **156,087** | 1.039 |
| meta r20 mine | 133,118 | 143,124 | 139,008 | **139,815** | 1.050 |
| meta r20 interchange | 137,912 | 134,380 | 135,903 | **135,563** | 0.983 |
| dense (park r28) | 90,079 | 88,101 | 92,051 | **90,284** | 1.002 |
| zoo (r25) | 90,295 | 90,394 | 95,113 | **94,895** | 1.051 |

Window-to-window noise at this load is +-3 % (an earlier 6-run window measured C10-2 alone at x1.02-1.06 on the same
boards); the honest reading is **x1.03-1.05 at r30 and on the zoo, about x1.0-1.05 at r20 and on `dense`**, i.e.
-0.6 to -0.9 µs per tick at park r30, against the plan's -1.8 to -2.7 µs for these two items: the grid build was
cheaper to begin with than its share suggested (the counting sort and the in-cell sorts are half of it; the key pass and
the records, which no incremental scheme avoids, are the other half). Wall clock, `bench_sim.py training` one window
(fresh cache `scratch/bench_cache_c10-bloons`): before (load ~9) r30 park / mine / interchange 53,906 / 56,272 / 54,098,
r20 139,498 / 131,951 / 130,706, dense 86,024, zoo 86,158; after (load ~6) 56,167 / 60,064 / 57,177, r20 145,840 /
139,817 / 136,905, dense 91,372, zoo 95,575 (part of it the lower load). `prof_boards.py` plain, after (load 5.6):
r30 55.9k / 60.8k / 57.7k, dense 91.2k, zoo 96.3k, r20 147.8k / 138.6k / 136.5k; every digest equal to the §1.2 gates
(r20 `864e829e577902e1` / `2b9fee96070e6849` / `f2572ed1a0c5f08f`, r30 `a26dc0b7b4e25879` / `487d7d1cfa79b59a` /
`e8fb3f5f095591dc`, dense `da425c7344df6b67`, zoo `1fba55a1e67cf784`). `Rollout.clone` unchanged (park r30 0.0123 ->
0.0115-0.0118 ms, mine 0.0224 -> 0.0223-0.0226, dense 0.0038, zoo 0.0033; the grid copy is the same size).

**Gates** (after each item, on its final code): all 69 named zoos of `tools/diff_engines.py --list-zoos` with
`--strict --every 1 --ticks 1800`: 68 equal with every tick native, `group1` stops at tick 0 on the Cobra spec refusal
as on main; `tests/fast` + `tests/conformance -m "not slow"` (`golden_digests.json` untouched), `tests/ci` (18
passed), `tests/decision -m "not slow"` (265 passed: `test_declog.py` B3 fixtures, `test_resident.py`,
`test_batch_forks.py`, `test_fast.py`, `test_forkpool.py`), `tools/diff_streams.py --preset fast` exit 0 with only known
fallbacks (`known_fallbacks.json` unchanged); `test_tasks_native.py -m slow` 41 passed; the grid check on the boards.

**Exactness traps.**

- A row-index change without a new `Bloons::row_epoch` would make the incremental build name the wrong rows: any new
  code that compacts, reorders or re-imports the bloon table must take a fresh epoch (`Bloons::new_row_epoch()`); rows
  may only be appended between epochs. The count guard catches a wrong row count, not a wrong row set: the check hook
  is what pins it, so a change near `compact`, `bloons_from`, `fill_row` or `purge_dead` reruns
  `test_grid_incremental.py`.
- Every row append must go through `fill_row` (it pushes the live-row list); a direct write of `b.n` would leave the
  row out of every BLOONS pass and the grid.
- The status-row list must stay ascending and hold live rows only: rows are ticked in ascending order, each at most
  once, always before the move reaches them (also with the ViralFrost interleave); a pass that ticked statuses out of
  row order would desynchronise the merge.
- The full path's insertion sort relies on rows placed in ascending row order (stable by the packed key alone), the
  incremental insertion compares (packed key, row) because its input is in previous-build order.
- `build_grid_impl`'s per-thread work arrays are not cleared between builds: every entry read must be written first in
  the same build (the key pass writes every live row's entries; purged rows' entries are never read).

### 10.21 C10-6: Task record split and collision allocations (2026-10-22, branch `c10-tasks`)

Item C10-6 of `docs/simulator/C10_PLAN_2026-10-21.md` §2.6 on base main 6c7dbdd (numbered 10.21: `c10-shadow` and
`c10-towers` hold 10.17 / 10.20 on their trees). Layout and allocation only: no pack change, ABI 17, no new flags,
FMA scan clean, the same reads and writes in the same order.

**Task split.** `Task::l` (`LiveTask`, 552 bytes) and `Task::c` (`ColTask`, 392 bytes) moved behind the existing
`Box<T>` (fs_modifiers.h, null until `make()`, deep copy on clone), as `m`, `rd`, `pw` already were. **sizeof Task
1,632 -> 704 bytes** (Projectile 656 unchanged); a projectile, the bulk of the tasks, no longer default-constructs,
moves (CLEAN_TARGETS' in-place shift) and copies (clone) ~950 bytes of unused inline state. Every builder of a kind
that owns a box calls `make()` where it builds the task (fs_tasks.cpp `do_aoe`, `make_timer`, `do_chain`,
`do_spawn_event`, `do_sacrifice`; fs_collectables.cpp `make_hover`, `fire_collectable`, `random_fire`; the imports
`live_from`, `col_task_from`); the rest is the mechanical `.` -> `->` rename (fs_tasks, fs_collectables, fs_io,
fs_match `fix` lambda, fs_actions' RandomFire user-tower loop, fs_obs `collectable_views`). The power kinds mirrored
their id into `c.id` so `Task::id()` found it; `id()` now reads `pw->id` for `TK_PW_*` (every builder set `c.id =
pw->id` and nothing rewrites `pw->id`), so the mirror writes are gone and a power task owns no ColTask.
`col_on_round_end`, also called for the power kinds, tests the box first (the inline default was false).

**Collision allocations, step 0.** Counting scopes (`FS_PROF_ALLOC`, fs_prof.h: calls and operator-new calls,
no clock read, so they add no timer overhead to the timed rows) on `on_collision`, `hit_moabs` growth, `ring_add`,
`apply_damage_f`'s stats, `do_status_task` and `run_proj_children`. Park r30, per tick: `on_collision` 3.8 calls /
10.4 allocations, of which `run_proj_children` (the hit / terminate sub-tasks) 10.65; `ring_add` 0.12 (C9-4 already
reserves), status task 0.34, stats 0, `hit_moabs` growth 0. So the plan's `SmallVec` for `hit_moabs` would change
nothing; the allocations were the sub-task contexts' `TCtx::path` buffers: one per `run_proj_children` call (its first
child), one per `run_children` call (which `aoe_apply` makes once per bloon per child) and `aoe_apply`'s
one-element index vector per child.

**Collision allocations, the change.** `LentBuffer<int>` (fs_scratch.h, appended): a guard that lends a `Scratch<int>`
lease's buffer to a vector for a scope and takes it back at the end; `run_children`'s and `run_proj_children`'s
`TCtx` paths use it, `aoe_apply`'s index list is a lease. Only the storage moves; the path contents are written as
before. Collide allocations 9.85 -> 0.52 per tick at park r30.

**Profile rows (profile builds alternating in subprocesses, best window of 3 x 2 runs, load 9.5; µs per tick |
allocations per tick).**

| row | park r30 base | branch | mine r30 base | branch | inter. r30 base | branch | park r20 base | branch |
|---|---|---|---|---|---|---|---|---|
| tick | 24.13 \| 27.4 | 22.84 \| 15.4 | 23.41 \| 26.9 | 22.30 \| 14.9 | 23.34 \| 32.0 | 22.96 \| 18.3 | 10.78 \| 10.0 | 10.63 \| 5.9 |
| TASKS | 4.12 \| 14.4 | 3.81 \| 2.8 | 4.48 \| 14.8 | 4.18 \| 3.1 | 4.83 \| 16.7 | 4.63 \| 3.5 | 2.11 \| 5.4 | 2.03 \| 1.5 |
| · projectile collide | 1.81 \| 9.8 | 1.63 \| 0.5 | 2.11 \| 10.3 | 1.92 \| 0.6 | 2.27 \| 11.3 | 2.13 \| 0.7 | 0.94 \| 3.1 | 0.88 \| 0.2 |
| · spawn_projectile | 0.21 \| 1.8 | 0.15 \| 1.3 | 0.24 \| 1.8 | 0.17 \| 1.4 | 0.26 \| 2.2 | 0.19 \| 1.7 | 0.12 \| 1.1 | 0.08 \| 0.8 |
| CLEAN_TARGETS | 0.27 | 0.20 | 0.41 | 0.29 | 0.38 | 0.28 | 0.13 | 0.11 |
| operator new per tick | 27.6 | 15.6 | 27.0 | 14.9 | 32.1 | 18.4 | 10.1 | 6.0 |

(mine r20 / interchange r20: operator new 9.8 -> 6.3 / 8.9 -> 6.0, TASKS 1.97 -> 1.91 / 1.41 -> 1.31.) The tick rows
under load mix in noise; the alternating plain build below is the comparison.

**Throughput, plain builds, thread CPU (ticks/s, one core; each build a copied `_cfull` loaded in its own
subprocess, alternating, 1,800 ticks per board, best window).** Run 1: 4 runs x 3 windows, load 9.2-9.3; run 2: 8 runs
x 5 windows, load 9.7-10.0 (the slow sweeps and other agents' jobs were running; no quieter window).

| board | base run 1 | branch run 1 | × | base run 2 | branch run 2 | × |
|---|---|---|---|---|---|---|
| meta r30 park | 54,010 | 55,275 | 1.023 | 54,503 | 55,073 | 1.010 |
| meta r30 mine | 57,411 | 59,811 | 1.042 | 59,681 | 60,534 | 1.014 |
| meta r30 interchange | 56,853 | 57,322 | 1.008 | 56,897 | 58,006 | 1.019 |
| meta r20 park | 148,072 | 150,471 | 1.016 | 148,052 | 150,354 | 1.016 |
| meta r20 mine | 137,814 | 139,768 | 1.014 | 139,031 | 140,973 | 1.014 |
| meta r20 interchange | 137,274 | 138,190 | 1.007 | 135,708 | 138,188 | 1.018 |
| dense (park r28) | 89,720 | 89,792 | 1.001 | 87,660 | 89,855 | 1.025 |
| zoo (r25) | 89,489 | 90,279 | 1.009 | 89,873 | 90,394 | 1.006 |

**×1.01-1.02** (about -0.2 to -0.4 µs at r30, -0.1 µs at r20), at the low end of the plan's *est.* -0.4 to -0.7 /
-0.2 to -0.4 µs: allocations were cheap on this allocator, and the per-row passes over tasks are a small part of TASKS
(CLEAN_TARGETS -0.07 to -0.12 µs). Digests equal in every window of both builds: park / mine / interchange r30
`a26dc0b7b4e25879` / `487d7d1cfa79b59a` / `e8fb3f5f095591dc`, r20 `864e829e577902e1` / `2b9fee96070e6849` /
`f2572ed1a0c5f08f` (fresh cache `scratch/bench_cache_c10-tasks`, generated with `--snap-rounds 20,30`: the C10 plan
§1.2 rows), `dense` `da425c7344df6b67`, zoo `1fba55a1e67cf784`; 0 Python ticks. **`Rollout.clone` unchanged**
(ms, run 2 minimum: 0.0119 -> 0.0119 / 0.0223 -> 0.0214 / 0.0125 -> 0.0125 / 0.0140 -> 0.0141 / 0.0123 -> 0.0125 /
0.0116 -> 0.0115 / 0.0039 -> 0.0038 / 0.0033 -> 0.0033): the boxes allocate only for the timers / collectables a board
holds, and the smaller copy of every projectile offsets them. Wall clock, `bench_sim.py training` (one window each,
before load ~6, after load ~9.5-11): step r20 141.4k / 131.3k / 132.2k -> 141.2k / 133.4k / 132.5k, r30 52.8k / 57.2k /
55.7k -> 52.8k / 57.9k / 54.8k (park / mine / interchange), dense 86.6k -> 85.0k, zoo 86.8k -> 87.4k: within the load
noise, which is why the thread-CPU alternation above is the comparison.

**Gates.** All 69 named zoos of `tools/diff_engines.py --list-zoos`, `--strict --every 1 --ticks 1800`: 68 equal with
every tick native, `group1` stops at tick 0 on the Cobra spec refusal (`task:BoostReducer`, as on main).
`tests/fast` 374 passed, 227 skipped; `tests/conformance -m "not slow"` 1,193 passed, 21 xfailed (golden digests
untouched); `tests/ci` 18 passed, 24 skipped; `tools/diff_streams.py --preset fast` 8 streams equal, every fallback
known, `known_fallbacks.json` unchanged; `tests/decision -m "not slow"` 299 passed (B3 fixtures byte-equal). Slow sweeps
(`tests/fast -m slow`: `test_full_tick`, `test_core_diff`, `test_sweep_native`, `test_subtowers_native`,
`test_aircraft_native`, `test_tasks_native`): run on the merged result 8835703 (below), **167 passed, 0 failed**.

**After the merge of main 20c1144** (c10-forks part 1, c10-towers, c10-shadow, c10-bloons; 29a3150): c10-shadow's
`fullsim.cpp` readers (`task_node`, `shadow_cash_exact`, `shadow_guards`, the side fingerprint) renamed to `->`
(each guarded by a kind that owns its box); rebuilt, ABI 17, FMA clean. 69 zoos strict every tick 1,800 ticks: 68
equal, every tick native, `group1` the Cobra refusal at tick 0; `tests/fast` 392 passed, 228 skipped;
`tests/conformance -m "not slow"` 1,193 passed, 21 xfailed; `tests/ci` 18 passed, 24 skipped; `diff_streams --preset
fast` 8 streams equal, fallbacks all known; `tests/decision -m "not slow"` 333 passed. Board digests on
`scratch/bench_cache_c10-tasks` unchanged (the eight above, load 10.1). Slow native sweep on 8835703 (`tests/fast -m
slow`, 167 tests): `test_full_tick` 27 + `test_core_diff` 46 passed in one serial run, then (no pytest-xdist; the sweep
tests are single-threaded, ~5-15 min each) parallel runs: `test_sweep_native` all 21 towers passed, `test_subtowers_native`
17, `test_aircraft_native` 15, `test_tasks_native` 41 passed; 0 failed.

**Exactness traps.**

- A `Task` kind that owns `l` or `c` must `make()` it where the task is built, including any new import path; a
  reader that can meet any kind (`Task::id()`, `target_bloon()`, `col_on_round_end`) must test the box, and return
  the old inline default when it is null.
- `Task::id()` of a power kind is `pw->id`: a power task built elsewhere must set `pw->id` (there is no `c.id` mirror).
- A moved-from `Task` has null boxes (CLEAN_TARGETS' shift, the pending-list splice): never read a task after moving it.
- `LentBuffer` relies on the Scratch pool's LIFO order: declare it after the vector's owner in the same scope, never
  hold it across a scope that outlives a later lease.


## 11. Bridge (wave 1: native set, no silent fallback, engine diff)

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

## 12. CI engine diffs (C6) and the pinned toolchain (C7)

Branch `cpp-ci` (2026-10-18, from main `8178ef1`, `_cfull` ABI 11).

### 12.1 Engine-diff streams (`tools/diff_streams.py`, `tests/ci`)

**What runs.** A stream is recorded on the Python reference and replayed on the full-tick C++ engine:

1. Record: a `core="py"` Match driven by `runner.drive` one tick at a time. `state_digest` is kept at every 60th tick,
   at every tick right after an action was submitted (its apply tick) and at the last tick.
2. Replay: the action log (submit ticks, submit order, so the same `seq`) on a `fast.Rollout` from the same start
   state, with the **production native set** (`BLOONSIM_NATIVE_TOWERS` unset; `--native-towers all|none|A,B` for ad hoc
   runs). The digest is compared at every sampled tick.
3. On the first mismatch, `diff_engines.diff_engines` reruns the inputs on both engines up to that tick and explains it.
   If that rerun finds no divergence, the Python replay of the log does not reproduce the recording: a replay problem,
   not an engine one, and the report says so.
4. The Rollout's fallback reasons (C++-side ticks run on Python, `FallbackReason` without the tower id) are checked
   against `tests/ci/known_fallbacks.json`.

Kinds of stream:
- `meta`: `load_strategy("meta")` against itself (Bloonchipper, Banana Farm, Monkey Apprentice), decisions every 6
  ticks, on `park, hydro_dam, mine, interchange, swamp, the_rift`.
- `random`: two `RandomActionPlayer`s (seeded; each decision every 6 ticks submits one action with probability 0.6).
  Actions come from the whole catalogue: PlaceTower (the first legal spot of 10 random ones, else an illegal one),
  UpgradeTower, SetTargeting (bogus modes included), SetAimPoint, UseAbility (with and without a target tower),
  TowerCommand (flight_mode / move_target), SellTower, ActivatePower (the forced Boosts Only powers), CollectAt /
  HoverCollect / SetCursor, WithdrawBank and SendBloons (camo / regrow). About 5 % of tower ids are bogus. Loadouts are
  two native types plus one random type from `gd.player_towers`. Players start with 12,000 cash and 10^6 lives.
  Types outside the native set and non-Bloon powers (`EARLY_POWER_CATEGORIES`, Python-only until package 8) appear
  only in the last 40 % of the stream, so most of it runs natively and the end still exercises the hand-overs.

Presets (`diff_streams.PRESETS`, ids `kind:map:sSEED:rROUNDS:tMAXTICKS`):

| preset | streams | runtime (this machine) |
|---|---|---|
| `fast` (in `tools/ci_local.py`) | meta, 6 rounds, seed 1, on the six maps; random, 2400 ticks, on park (seed 3) and the_rift (seed 2) | ~55 s for `tests/ci` (12 tests) |
| `slow` (`-m slow`) | meta, 18 rounds, seeds 1-3, on the six maps; random, 9000 ticks, seeds 1-3, on park and the_rift | ~16 min (24 streams; ~525 s Python recording, ~300 s C++ replay, measured while the gate ran alongside) |

**Commands.**

```
python3 -I tools/venv_run.py <wt> tools/ci_local.py                          # the gate (tests/ci fast preset included)
python3 -I tools/venv_run.py <wt> -m pytest -q -m slow tests/ci              # the full variant
python3 -I tools/venv_run.py <wt> tools/ci_local.py --streams [fast|slow]    # the stream table instead of pytest
python3 -I tools/venv_run.py <wt> tools/diff_streams.py --maps park,mine --seeds 1,2 --rounds 12 --every 30
python3 -I tools/venv_run.py <wt> tools/diff_streams.py --kind random --maps park --seeds 4 --max-ticks 5000
python3 -I tools/venv_run.py <wt> tools/diff_streams.py --preset fast --update-allowlist
```

`diff_streams.py` prints one row per stream: ticks, actions accepted / submitted, digest samples, native-tick share,
Python ticks, seconds on each engine, and the result. Then come the native-tick share per map and the fallback
reasons, each with its allowlist status (`known` / `NEW`) and any `allowlist stale` entries. Exit codes: 0 = all equal
and no new reason, 1 = a divergence, 4 = a new fallback reason, 2 = a usage error.

**Reading a failure.**
- `DIGEST MISMATCH at sampled state.tick T` is followed by the `diff_engines` report. `FIRST DIVERGENCE: state.tick
  T0` is the exact tick: the trace frame is T0-1, the first slot / entity / field comes first (real = Python,
  sim = C++), then every differing state field (RNG streams, tasks, events ...). Reproduce it with `diff_engines.py`:
  the recorded inputs are deterministic, so `diff_streams.py --maps M --seeds S --rounds R` gives the same stream.
- A `NEW fallback reasons` failure means the C++ side ran ticks on Python for a reason not in the allowlist. Either a
  refusal was introduced (a regression: fix it), or a package changed what is refused (a type became native and its
  higher tiers are now the refusal, a reason's text changed). Then refresh the allowlist.
- `allowlist stale` (a `UserWarning` at the end of the module, and a line in the CLI table) means an entry was recorded
  for a stream that ran but no longer produced it: the refusal is gone. Refresh the allowlist to drop it.

**Updating the allowlist when a package lands.** Merge, rebuild (`tools/build_core.py`), then run
`diff_streams.py --preset fast --update-allowlist` and `--preset slow --update-allowlist`. Each run records the
streams it ran: entries of streams that did not run are kept, and entries whose streams all ran without them are
dropped. New entries get the detail as an escaped glob, and a `spec` reason's upgrade sequence becomes `(*)` (one
entry per tower type and cause). Fill in the `note` of new entries. Review the diff of `known_fallbacks.json`: it is
the list of what the C++ engine still refuses on bot-shaped play.

**Status on main (2026-10-18, `8178ef1`).** Every stream is digest-equal on every sample.

Native-tick share of the C++ side (the share of ticks not run on Python):

| stream | park | hydro_dam | mine | interchange | swamp | the_rift |
|---|---|---|---|---|---|---|
| meta, 6 rounds (fast) | 100 % | 100 % (2 Boost ticks) | 100 % | 100 % | 100 % | 100 % |
| meta, 18 rounds, seeds 1-3 (slow) | 65.5 % | 49.7 % | 65.7 % | 67.0 % | 64.6 % | 66.5 % |
| random, 2400 ticks (fast) | 85.0 % | | | | | 99.6 % |
| random, 9000 ticks, seeds 1-3 (slow) | 59.1 % | | | | | 66.1 % |

The allowlist (17 entries) is the current list of refusals. By Python ticks over the slow preset:
- `spec: MonkeyApprentice(*): task:ChainTasks`: 130,818 ticks in all 18 meta streams. The meta Apprentice upgrade
  (seq `(1, 0, 0)`) holds every later tick of the match on Python. This is the biggest refusal for meta training.
- `task: projectile reference`: 15,921 ticks. These are Red Hot Spikes and other power projectiles (package 8).
- `tower_type: SpikeFactory`: 7,006 ticks.
- `spec: BombTower(*): task:TimerFire`: 3,894 ticks.
- `spec: BoomerangThrower(*): task:RestoreAmmo`: 288 ticks.
- `task: projectile of a removed tower with StatusEffect tasks`: 10 ticks.
- One-tick action refusals:
  - `ActivatePower TowerPower_Boost / TrackPower_RedHotSpikes` (package 8);
  - `UpgradeTower` to a non-compiling tier;
  - `SellTower` with a RoundSellPriceModifier / GoneTower;
  - `PlaceTower SpikeFactory`;
  - `PlaceTower <native type> (lifecycle not native ... or no map mask)`: six types, random streams only, worth a look.

Tests: `tests/ci/test_engine_diff_streams.py`:
- `test_stream_fast[*]` (8) and `test_stream_slow[*]` (24, slow);
- a divergence planted in the Python INCOME phase, reported as state.tick 138, `player.cash`;
- random-stream catalogue coverage: every action kind, accepted and rejected ones, action ticks sampled;
- the allowlist logic (classification, escaping, stale entries, update) and the format of the allowlist file.

### 12.2 Pinned toolchain (C7)

`bloonsim/cpp/TOOLCHAIN.json` holds the pin. `bloonsim/toolchain.py` reads and compares it; it uses the standard
library only, so `build_core` can use it before importing the fresh module. The pin records:
- the compiler: Apple clang, major 17 (`Apple clang version 17.0.0 (clang-1700.6.3.2)`, target
  `arm64-apple-darwin25.5.0`), read from `<cxx> --version` by the build script;
- the flag groups: link `-bundle -undefined dynamic_lookup`, `-std=c++17`, release `-O2 -DNDEBUG` / debug `-O0 -g`,
  common `-ffp-contract=off -fno-fast-math -fno-unsafe-math-optimizations -fPIC -Wall -Wno-unused-function
  -fvisibility=hidden`;
- Python 3.14.6, numpy 2.5.3, platform `darwin-arm64`.

This machine is the reference platform; cross-platform bit identity is not a goal.

`tools/build_core.py`:
- **Before building**, it compares the installed toolchain with the pin. A different compiler family, compiler major
  version, flag list (order included) or platform fails the build with the list of drifts. `--allow-toolchain-drift`
  builds anyway: it prints a `!!` banner, records `DRIFT: ...` in `BUILD_INFO["toolchain"]` and appends
  `TOOLCHAIN DRIFT ALLOWED: ...` to the `import ok` line. A different exact compiler version, Python or numpy version
  is only a warning. `--pin-toolchain` rewrites the pin from the installed compiler. Use it only when the reference
  compiler is changed on purpose, and then re-run `tests/fast` and `tests/ci`.
- **The FMA scan** is unchanged.
- **The full module** is compiled through `bloonsim/cpp/full/module_stamp.cpp`. That file renames and wraps
  `fullsim.cpp`'s `PyInit__cfull` (so `fullsim.cpp` is unchanged) and adds `_cfull.BUILD_INFO`: a JSON string, passed
  as `-DBLOONSIM_BUILD_INFO`, holding the compiler, flags, Python / numpy, platform, debug flag, expected ABI, sha256 of
  `bloonsim/cpp/full/*`, build time and the pin verdict.
- **After the import test**, each module must export the ABI its Python side expects (`ABI = N` read from
  `bloonsim/core.py` / `bloonsim/fast/__init__.py`). If not, the library is removed and the build fails. The `_cfull`
  stamp's source hash must equal the sources.

`bloonsim.fast`:
- `build_info()` returns the parsed stamp.
- `extension_problem()` also reports a **stale build**: a file in `bloonsim/cpp/full` with a newer mtime than the
  loaded library, and a source hash different from the stamp's. A checkout or merge that only touches mtimes is not
  stale. It is reported as `FallbackReason("extension", "stale build: ... changed after _cfull...so was built")`, so
  `training_check` / `native_problems` and `require_extension` (used by `diff_engines`) refuse it.
- `Rollout` still runs a loaded build whose ABI matches; only the training gate and the strict tools refuse it.

Tests: `tests/fast/test_toolchain.py`. The pin is well formed and its flag groups are the build script's. The running
build matches the pin (stamp present, ABI, family / major, flags, verdict `pinned`, platform, source hash current,
`extension_problem()` None). The installed compiler matches the pin. Further cases:
- the version parser (Apple clang, LLVM clang, gcc);
- drift classification (major, family, flags as hard; exact version, numpy as soft);
- `check_toolchain` refusing a drift unless allowed;
- C-string escaping of the stamp;
- `stale_reason` with real mtimes (newer + changed = stale, touched only = not stale, older = not stale);
- `extension_problem` / `require_extension` / `training_check` on a monkeypatched source list with a newer mtime.
