# Building the native engine

The engine has a Python reference (`bloonsim/engine`, `bloonsim/match`) and two C++ extensions that must be
bit-identical to it: `bloonsim._ccore` (hot loops, `bloonsim/cpp/ccore.cpp`, ABI in `bloonsim/core.py`) and
`bloonsim._cfull` (the whole tick, `bloonsim/cpp/full/`, ABI in `bloonsim/fast/__init__.py`). The built `.so` files
are git-ignored, so every checkout and every worktree builds its own. The full history of the port and every
benchmark is in `archive/docs/simulator/PERFORMANCE.md`.

## Build

```
python3 -I "<main checkout>/tools/venv_run.py" "<worktree root>" tools/build_core.py
        [--only ccore|full] [--debug] [--check-only] [--allow-toolchain-drift] [--pin-toolchain] [--profile|--sample]
```

- `tools/venv_run.py` runs the script with the main checkout's `.venv` packages and the worktree as cwd and first
  `sys.path` entry, so the build lands in that worktree (`bloonsim/_ccore.cpython-314-darwin.so`,
  `bloonsim/_cfull.cpython-314-darwin.so`). A worktree cannot start the venv python directly; always go through it.
- The `_cfull` unity build dominates the build time; give the command a 10-minute timeout.
- The steps, per module: toolchain check against the pin, `clang++` compile, FMA scan of the disassembly, import
  test, ABI check. Success ends with `FMA check ok`, `import ok: bloonsim._ccore ABI N` and
  `import ok: bloonsim._cfull ABI N; Apple clang 17, toolchain pinned`.
- `_cfull` is compiled through `bloonsim/cpp/full/module_stamp.cpp`, which wraps `fullsim.cpp`'s module init and
  adds `_cfull.BUILD_INFO` (compiler, flags, Python / numpy, platform, expected ABI, sha256 of `bloonsim/cpp/full/*`,
  the pin verdict). `bloonsim.fast.extension_problem()` reports a stale build (a source newer and changed since the
  stamp); the training gate and the strict tools (`diff_engines`) refuse it, `Rollout` still runs it.
- `--profile` / `--sample` are measuring builds (phase timers / SIGPROF sampler), never for play or training.
- After an engine change: `-m pytest -q tests/fast -x` (differential C++ vs Python), `tests/ci`, and
  `tools/diff_streams.py` for the engine-diff streams; goldens in `tests/conformance` must stay untouched.

## Exactness rules

- **float32 order.** Every float32 operation is written in the reference's order, one rounding per operation
  (`dx*dx + dy*dy` is two products then a sum; `x0 + (x1-x0)*t` is three operations).
- **No fused multiply-add.** Flags `-ffp-contract=off -fno-fast-math -fno-unsafe-math-optimizations`; arm64
  contracts `a*b+c` into `fmadd` by default. The build disassembles each library and deletes it if any
  `fmadd/fmsub/fnmadd/fnmsub/fmla/fmls` (x86 `vfmadd*/vfmsub*/vfnmadd*`) is found.
- **Conversions.** double -> float32 through `(float)x` (round-to-nearest-even, = `np.float32`); finite overflow
  raises `OverflowError` like `struct`; float -> int64 cell indices by the C cast (= numpy `astype`, arm64 `fcvtzs`).
- **Ordering.** numpy `lexsort` keys as comparators (NaN last, ties by index); `searchsorted` left / right =
  `lower_bound` / `upper_bound`; close mode keeps the last minimum. No RNG in ported loops; iteration in vector or
  grid-scan order.
- **No hidden state.** Static data (route packs, compiled filters) are caches keyed by GameData identity.
- A missing or ABI-mismatched build falls back to Python (`MatchConfig.core`, else `BLOONSIM_CORE`, else `cpp`
  when built); `MatchConfig.core` is outside `__eq__` and `state_digest`, so both cores give the same digests.

## Toolchain pin

`bloonsim/cpp/TOOLCHAIN.json` (read by `bloonsim/toolchain.py`, standard library only):

| item | pinned |
|---|---|
| compiler | Apple clang 17 (`17.0.0 (clang-1700.6.3.2)`), target `arm64-apple-darwin25.5.0` |
| flags | `-bundle -undefined dynamic_lookup -std=c++17`, release `-O2 -DNDEBUG` (debug `-O0 -g`), `-ffp-contract=off -fno-fast-math -fno-unsafe-math-optimizations -fPIC -Wall -Wno-unused-function -fvisibility=hidden` |
| runtime | Python 3.14.6, numpy 2.5.3 (`pyproject.toml` pins the same), platform `darwin-arm64` |

A different compiler family / major, flag list (order included) or platform fails the build;
`--allow-toolchain-drift` builds anyway with a `!!` banner and `DRIFT` in the stamp. A different exact compiler,
Python or numpy version is a warning. `--pin-toolchain` rewrites the pin; only when the compiler is changed on
purpose, then rerun `tests/fast` and `tests/ci`. This machine is the reference; cross-platform identity is not a goal.
Tests: `tests/fast/test_toolchain.py`.

## Measured costs (one core, plain build, Apple Silicon)

| what | cost | source (PERFORMANCE.md) |
|---|---|---|
| `_cfull` step, boards r5-r12 / r20 / r30 | 229k-415k / 91k-105k / 52k-59k ticks/s | §10.11, §10.16 |
| clone of a native state, r30 | 0.007-0.023 ms | §10.19 |
| finder fork (kill + vulnerability mix), r13, 2,223 ticks per fork | 13.4 ms | §10.17 |
| finder fork, r26, 3,069 ticks per fork | 35.0 ms | §10.17 |
| shadow (one-field) fork vs two-field, r30 | x0.43-0.53 per tick; x0.59-0.63 engine time per valid fork | §10.19 |
| search fork budget assumed by the plan | 5-20 ms per fork, 8 workers, 50-150 forks per decision | `docs/PLAN.md` §D |

The finder rows were measured with `tools/prof_forks.py` (no longer in `tools/`); the method and the benchmark suite
(`tools/bench_sim.py`, `tools/bench/`) are described in the archived document.
