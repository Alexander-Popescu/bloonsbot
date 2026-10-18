# C++ full-tick engine resync spec (Phase C, wave 2)

This is the checklist the wave-2 porters work from. It lists every rule of the Python reference engine
(`bloonsim/engine`, `bloonsim/match`) that the C++ full-tick engine (`bloonsim/cpp/full/*`, module `bloonsim._cfull`)
must reproduce bit for bit, so that `state_digest` stays equal between `core="py"` and `core="cpp_full"`.

Baseline: branch `cpp-audit` = main `3d0a719` (`semantics-v1`). The Python engine at this commit matches the real
traces listed in `docs/simulator/engine_semantics.md` ("ES"), section "Verified against real trace 2026-10-17", tick
for tick. Where Python and ES disagree, **Python wins** (it is what the traces verified); the few such places are
flagged in section 5.

## 0. How to use this document

The checklist rows live in two part files; this file keeps the shared preamble:

* `cpp_resync_a.md` (rows `A-*`): bloons, paths, statuses, damage, spawning, freeplay, sends, Bloon powers, rounds
  and reseed, economy, network, actions, power trackers, state/digest conventions, float32 and ordering traps.
* `cpp_resync_b.md` (rows `B-*`): towers, weapons, targeting, tasks, projectiles, aircraft, sub-towers, collectables
  and the per-tower verdicts.

* Each checklist row has an ID (`B-07`), the rule in one or two sentences, the Python location
  (`file:function:line`, paths relative to `bloonsim/`), the ES section and binary address when ES cites one, the
  test that pins it, and the C++ state at the baseline.
* C++ state vocabulary:
  * **present**: `bloonsim/cpp/full` implements the rule as the Python code does today;
  * **stale**: C++ has code for it, but it predates a Python change (the row says what differs);
  * **absent**: no C++ code;
  * **n/a**: a trace-replay feature (Sandbox, spectator mirrors, trace export) that `fast/bridge.check_supported`
    routes to Python by design. A porter may skip it unless the work package says otherwise.
* `[10-17]` marks a rule changed or settled on 2026-10-17 (`git log --since=2026-10-17 -- bloonsim/engine
  bloonsim/match`, about 70 non-merge commits). These deserve the most care: none of the tower-side ones is in C++.
* Tests are relative to `tests/`. `verify/*` and `trace_real/*` replay real game traces; `ws9/*`, `powers/*`,
  `check/*` pin binary-derived rules with synthetic states; `fast/*` are the C++/Python differential tests. A porter
  should add every ported subsystem to `fast/test_full_tick.py` (digest equality against Python) and re-run the
  `verify/*` test of each tower it unlocks with `core="cpp_full"` (see `verify/test_boomerang_trace2.py::
  test_full_engine` for the pattern).

### 0.1 What the C++ engine runs today

* `fs_match.cpp` `step_tick`: the whole tick driver, network, income, PROFILE, END_CHECK, and two native actions
  (SendBloons; ActivatePower for opponent-targeted pure speed Bloon powers).
* `fs_bloons.cpp`: the BLOONS phase with only two statuses (BloonSpeedBoost, BloonSpeedBoostEffect), pops, children,
  regrow (lineage history incl. the `[fix-regen]` pop-back), leaks, spawn modifiers of the Bloon Boost kind.
* `fs_round.cpp`: ROUND_SPAWNING, the sent queue (G4 head timing, mirror queue check), round flow, freeplay rounds.
* `fs_towers.cpp`: "stage 2a" towers, weapons, targeting, Forward projectiles, Damage / MultiFire / AreaOfEffect
  tasks. **It is switched off**: `fast/bridge.py:NATIVE_TOWERS = False` (line 72) routes every state that holds a
  tower or a live task to Python, because this code predates the 2026-10-17 trace fixes. Its targeting scan
  (`scan_distance_grid`) and the bank round-start shot were ported on 2026-10-17; everything else on the tower side
  is stale or absent.
* `fast/static.py:_node` (line 194) compiles a weapon tree for C++ and refuses (SpecUnsupported) every task type but
  Projectile (Forward / no movement), Damage, MultiFire (no ShotDelay), AreaOfEffect (no Duration), cosmetic tasks and
  empty StatusEffects; `_weapon` (line 277) refuses UseBloonStore, MaxMoney, ForwardFiring. Section 3 lists the
  verdict per tower combo.
* `ccore.cpp` (the per-function C++ core used by the Python engine, not the full tick) already has bit-exact ports of
  `bloons_move`, `build_grid`, `target_scan` (incl. the `[fix-weapons2]` grid scan), `collide_rows`, `route_point`.
  They are the reference for any re-port of those loops.

### 0.2 Global conventions every package must follow

**Tick order** (`engine/phases.py:41`, ES §2.1): `APPLY_ACTIONS` (actions, then `apply_cursor`), `NETWORK`,
`ROUND_START_TIMERS`, then for slot 0 fully and then slot 1 (a slot whose player is `game_over` is skipped,
`match/match.py:_step_one:319`): `BLOONS`, `TASKS`, `TOWERS`, `ROUND_SPAWNING`, `AIRCRAFT`, `CLEAN_TARGETS`, `PROFILE`,
`ROUND_END_CHECK`, `INCOME`; then `END_CHECK`; `tick += 1`. Round-start hooks (`weapons.on_round_start`,
`powers.on_round_start`) run per field right after that field's waves load; the round-end hook
(`tasks.on_round_end`) runs when that field's round completes. Events are synchronous: a hook runs inside the phase
that raised it.

**Coordinates.** Engine state is side-local (0..240 x 0..320). The game computes in world coordinates: side-local +
`constants.FIELD_ORIGIN` = `{"left": (16, 0), "right": (256, 0)}` (`constants.py:96`). Every place where the game
sums positions in world units is listed in section 5 (paths, grid cells, child spacing, launch points, Forward /
Target / GoToTarget / MotionCurve / RotateAroundTower / ReturnToSender steps, MultiFire offsets, aircraft, carrier
curves, overlap tests). The world shadow of a projectile (`private["wpos"]`) is not digested state that C++ must
export exactly: it is re-seeded when it no longer rounds to `x/y` (`projectiles.py:_wpos:999`), C++ keeps it as
`Projectile::wx/wy` (`fs.h:661`).

**Precision** (ES §10, `f32.py`): float32 for positions, distances, health, every timer; float64 for cash, income,
`game_time`; ints for lives, pierce, damage after modifiers. Scalar Python code calls `f32()` after the operations it
rounds; numpy float32 array code rounds every element-wise op. C++ must use `double` where Python computes in Python
floats and `float`/`F()` where Python rounds, in the same order, compiled with `-ffp-contract=off` (no FMA). libm:
Python `math.sin/cos/atan2/sqrt/acos/hypot` are double; the game's `MATHS::` wrappers round the double result to
float; C++ must call the double functions and round, never `sinf`. `numpy.sqrt` on a float64 array, then
`.astype(float32)`, is also double then round.

**Digest** (`match/snapshot.py:_walk:62`): dataclass fields in declaration order (type name included), dicts in
insertion order, lists/tuples by kind, sets sorted, numpy arrays as dtype + shape + raw bytes, floats via
`float.hex`, ints as decimal. So C++ export (`fs_io.cpp`) must rebuild the same Python types (int vs float vs bool vs
None vs str, tuple vs list), the same dict key insertion orders, and the same live-task dataclass types. Section 2.20
lists the orders the digest depends on.

<!-- PART2 -->
