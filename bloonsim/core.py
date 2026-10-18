"""Engine core selection: the Python reference or the C++ hot loops (``bloonsim._ccore``).

The Python implementation in ``bloonsim.engine`` is the reference. Some hot loops have a bit-identical C++ port
(``bloonsim/cpp/ccore.cpp``, built by ``tools/build_core.py``). Which one runs is chosen per match:

1. ``MatchConfig.core``: ``"py"``, ``"cpp"`` or ``"cpp_full"`` (``None`` = the process default);
2. else the environment variable ``BLOONSIM_CORE`` (``py`` | ``cpp`` | ``cpp_full``);
3. else ``cpp`` when the extension is built, ``py`` otherwise.

``cpp_full`` [perf] runs whole ticks in the full-tick engine ``bloonsim._cfull`` (``bloonsim.fast``) while the
state is one it supports, else the ``cpp`` path. ``cpp`` silently means ``py`` when the extension is not built
(``available()`` tells which); ``cpp_full`` does too unless ``BLOONSIM_REQUIRE_NATIVE=1`` (then a missing or stale
``_cfull`` raises ``bloonsim.fast.NativeRequired``, and every fallback tick does). The choice never changes
results: tests/fast checks both cores against each other, digest for digest. The core is not part of the state
digest (``MatchConfig.core`` is excluded from ``snapshot.state_digest``).
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from bloonsim.engine.phases import StepContext

#: ABI of bloonsim/cpp/ccore.cpp this Python code calls; a stale build is ignored (rebuild: tools/build_core.py)
#: 4: ``make_routes`` takes the per-route ``underground_left_open`` flags (``(lo, hi]`` "node_only" span), the grid
#: overflow test is ``radius > min(cellW, cellH)``, and ``collide_rows`` uses CircleToLine (RE-BLOONS / WS9 sync).
#: 5: [fix-weapons2] ``target_scan`` takes the grid keys / cell window (First / Last grid scan).
ABI = 5

try:  # pragma: no cover - depends on the local build
    from bloonsim import _ccore as lib  # type: ignore[attr-defined]
except ImportError:  # not built
    lib = None  # type: ignore[assignment]
if lib is not None and getattr(lib, "ABI", None) != ABI:  # pragma: no cover
    import warnings

    warnings.warn(f"bloonsim._ccore ABI {getattr(lib, 'ABI', None)} != {ABI}: stale build ignored, using the "
                  "Python core (run tools/build_core.py)", RuntimeWarning, stacklevel=1)
    lib = None

CORES = ("py", "cpp", "cpp_full")
_SCRATCH_KEY = "core.cpp"

#: Pure helpers with no state (``bloonsim.f32.f32``, ``engine.targeting.row_of``) use their C version process-wide
#: whenever it is built, unless ``BLOONSIM_CORE=py`` is set when bloonsim is imported (benchmarks of the pure
#: reference). They return the same values either way.
PURE_FAST: bool = lib is not None and os.environ.get("BLOONSIM_CORE", "").strip().lower() != "py"


def available() -> bool:
    """True when the C++ extension is built and importable."""
    return lib is not None


def default_core() -> str:
    env = os.environ.get("BLOONSIM_CORE", "").strip().lower()
    if env in CORES:
        return env
    return "cpp" if lib is not None else "py"


def resolve(core: str | None) -> str:
    """The core that actually runs a Python-engine tick for a configured value (``None`` = default).
    ``"cpp_full"`` runs whole ticks in ``bloonsim._cfull`` when it can (``Match.step``, see :func:`full_tick`);
    the ticks it falls back to Python for use the C++ hot loops, like ``"cpp"``."""
    c = default_core() if core is None else core
    if c not in CORES:
        raise ValueError(f"unknown core {core!r} (expected one of {CORES})")
    return "cpp" if c in ("cpp", "cpp_full") and lib is not None else "py"


def full_tick(core: str | None) -> bool:
    """[perf] True when ``core`` asks for the full-tick C++ engine and ``bloonsim._cfull`` is built.

    [C5] No silent fallback under ``BLOONSIM_REQUIRE_NATIVE=1``: asking for ``cpp_full`` while the extension is
    missing or stale raises :class:`bloonsim.fast.NativeRequired` instead of running the Python engine."""
    c = default_core() if core is None else core
    if c != "cpp_full":
        return False
    from bloonsim import fast

    if not fast.available() and fast.strict_default():
        fast.require_extension()
    return fast.available()


def use_cpp(ctx: "StepContext") -> bool:
    """Whether the C++ loops run for this tick's match (memoized in ``ctx.scratch``)."""
    v = ctx.scratch.get(_SCRATCH_KEY)
    if v is None:
        v = resolve(getattr(ctx.ms.config, "core", None)) == "cpp"
        ctx.scratch[_SCRATCH_KEY] = v
    return v


def use_cpp_targeting(ctx: "StepContext", side: Any) -> bool:
    """``use_cpp`` for a weapon's target selection on ``side``. The C++ ``target_scan`` does not model the analysis
    hook ``SideState.target_exclude_types``, so a field with exclusions selects targets in Python (same results
    as the reference by construction; the C++ core is untouched)."""
    return use_cpp(ctx) and not side.target_exclude_types


def lib_or_raise() -> Any:
    if lib is None:
        raise RuntimeError("bloonsim._ccore is not built (run tools/build_core.py)")
    return lib
