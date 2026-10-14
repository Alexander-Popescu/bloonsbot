# bloonsim performance

Status: 2026-10-13, branch `fast`. Goal: at least 1000× real time (60,000 ticks/s) in mid-game, plus a fast clone/fork, for search and training. Chosen approach: C++ hot loops under Python. The Python engine stays the reference, and the C++ core must be bit-identical to it.

**Where it stands:**
- Mid-game simulation is **~3× faster**: 1.0–1.9k → 2.9–5.7k ticks/s without players.
- Clone is **~10× faster**: 3–8 ms → 0.3–0.6 ms.
- That is still **~15–20× short of 60k ticks/s**. Section 6 explains why the remaining time cannot be removed loop by loop, and what it takes to get there.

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

| Scenario | py (reference) | cpp | Speed-up |
|---|---|---|---|
| park, rounds 0–15, players included | 990 ticks/s | 2,260–2,300 ticks/s | 2.3× |
| hydro_dam, rounds 0–15, players included | 1,030 ticks/s | 2,300 ticks/s | 2.2× |
| park rollouts, rounds 2–6 | 1,220–1,900 ticks/s | 3,650–5,700 ticks/s | ~3× |
| park rollouts, rounds 9–15 | 770–1,140 ticks/s | 2,100–3,200 ticks/s | ~2.8× |
| dense: park round 28, 12 towers, 194 bloons at peak, sends queued | 600 ticks/s | 1,980 ticks/s | 3.3× |
| clone, round 12 of the park match | 7.2 ms | 0.5 ms | 14× |
| clone, park rounds 1–16 | 0.5–8.4 ms (grows with the logs) | 0.27–0.6 ms | — |
| clone, dense | 3.9 ms | 0.6 ms | 6.5× |

The clone speed-up applies to both cores; it comes from Python-side sharing (section 4).

### 2.1 Hotspots of the Python reference (baseline)

Per-phase wall time, park rounds 0–15 (`--phases`). Players account for the rest of the wall (~16%).

| Phase | µs/tick | Share of wall |
|---|---|---|
| TOWERS (targeting + weapon state machine) | 468 | 44% |
| BLOONS (statuses, move, pops, grid) | 273 | 26% |
| TASKS (projectiles, timers) | 109 | 10% |
| ROUND_SPAWNING | 15 | 1.4% |
| all other phases | 23 | 2% |

Dense scenario: TOWERS 1012, BLOONS 467, TASKS 198 µs/tick (59/27/12%).

cProfile, park rounds 0–15 (cumulative time, 40.7 s profiled):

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

Park rounds 0–15, per-phase wall time:

| Phase | µs/tick |
|---|---|
| TOWERS | 119 |
| BLOONS | 114 |
| TASKS | 42 |
| everything else | 25 |

That totals ~300 µs/tick, or about 3.3k ticks/s for the simulator alone. Dense scenario: TOWERS 208, BLOONS 204, TASKS 63 µs/tick.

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
| Speed (base × status factor, ZOMG floor, late ramp), Euler step, path interpolation, underground, regrow timers, the to-do rows | `process_bloons` (vectorized part) + `RuntimeRoute.positions_at` / `underground_mask` | `bloons_move` (+ `make_routes`) |
| Spatial grid: cell keys, `lexsort(row, -rbe, distToEnd, key)` | `engine.targeting.build_grid` | `build_grid` |
| Weapon FindTarget: eligibility (alive / popped / camo / underground / engine flags), range test, TargetingFilter (types, statuses, Camo/Regen columns), First / Last / Close / AnyInRange / Strong / Any / Manual* | `rows_in_range` + `apply_filter` + `find_target` (new `targeting.select_target` wraps all three) | `target_scan` |
| `rows_in_range` (also used by tasks / projectiles) | `targeting.rows_in_range` | `target_scan(mode=rows)` |
| Projectile broad phase plus narrow prefilter: cell window, overflow list, masks, circle test, swept segment | `projectiles._collide` (lines before the per-bloon loop, now `_collide_loop`) | `collide_rows` |
| Single-distance path lookups (spawns, children, curves) | `RuntimeRoute.position_at` (+ new `point_at`) | `route_point` |
| float32 rounding | `bloonsim.f32.f32` (struct) | `f32` |
| Bloon row by id | `targeting.row_of` | `row_of` |

Some things still run in Python inside these phases:
- the status seam (`tick_statuses`, `regrow_rate`), at its original place: after the leak test, before the move;
- the resolution loop (leak / pop / regrow);
- the per-bloon collision loop (`on_collision`, hit memory);
- Arc and unknown target modes (scanned in C++, picked in Python);
- `TargetingFilter` shapes that `compile_filter` does not model (e.g. a string instead of a list).

**Speed chain (merge note).** Main commit 46b8e47 computes the float32 speed chain for bloons with 2+ speed statuses (`StatusTick.scale_speed`). It is not on this branch yet. `bloons_move` already accepts a per-row speed override (`ov_has_s` / `ov_s`). When merging, set `ov_has_s=True, ov_s=st.scale_speed(float(speed_table[type]))` for rows with `len(st.speed_scales) > 1` in `bloons._move_cpp`. The ZOMG floor and the late ramp then apply as in main.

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
- the tower zoo: all 22 loadout towers, two upgrade paths each, round 25 plus a full send queue, digests every 30 ticks;
- the grid arrays;
- 800 random target selections (every mode, filters, ranges);
- 1000 random projectile collision prefilters;
- fork lockstep;
- fast clone against pickle clone;
- the three golden matches under both cores, against `golden_digests.json`.

**`-m slow`:** rounds 12–15 on park and hydro_dam with four strategy pairs, and the zoo at round 32 on park and round 20 on hydro_dam, for 1200 ticks.

**Goldens.** The stored goldens were stale on main: the implementation set changed when BloonChipperSuck landed, so all three were skipped. New "complete" goldens were generated from the unmodified HEAD reference (`git archive` of the commit before any port). Both cores reproduce them.

`tests/ws7/test_ws7_meta_strength.py::test_meta_beats_pool_opponent_on_park[eco_rush]` fails on main as well (49 lives), with identical results on both cores. It is a strategy-strength issue, not a core issue.
