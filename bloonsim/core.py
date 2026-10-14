"""Engine core selection: the Python reference or the C++ hot loops (``bloonsim._ccore``).

The Python implementation in ``bloonsim.engine`` is the reference. Some hot loops have a bit-identical C++ port
(``bloonsim/cpp/ccore.cpp``, built by ``tools/build_core.py``). Which one runs is chosen per match:

1. ``MatchConfig.core``: ``"py"`` or ``"cpp"`` (``None`` = the process default);
2. else the environment variable ``BLOONSIM_CORE`` (``py`` | ``cpp``);
3. else ``cpp`` when the extension is built, ``py`` otherwise.

``cpp`` silently means ``py`` when the extension is not built (``available()`` tells which). The choice never changes
results: tests/fast checks both cores against each other, digest for digest. The core is not part of the state
digest (``MatchConfig.core`` is excluded from ``snapshot.state_digest``).
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from bloonsim.engine.phases import StepContext

#: ABI of bloonsim/cpp/ccore.cpp this Python code calls; a stale build is ignored (rebuild: tools/build_core.py)
#: [merge] 4: the RE-BLOONS merge changed the Python reference in ways ccore.cpp (ABI 3) does not implement yet, so
#: an ABI-3 build is ignored and the Python core runs: underground intervals are ``(lo, hi]`` for the confirmed
#: "node_only" span (``RuntimeRoute.underground_left_open``; ccore ``in_underground`` / ``route_point`` /
#: ``bloons_move`` test ``[lo, hi)``), and the grid overflow test is ``radius > min(cellW, cellH)`` (ccore
#: ``rad > cw``; equal while cells are square). The C++ sync must port these and set ``ABI = 4`` in ccore.cpp.
ABI = 4

try:  # pragma: no cover - depends on the local build
    from bloonsim import _ccore as lib  # type: ignore[attr-defined]
except ImportError:  # not built
    lib = None  # type: ignore[assignment]
if lib is not None and getattr(lib, "ABI", None) != ABI:  # pragma: no cover
    import warnings

    warnings.warn(f"bloonsim._ccore ABI {getattr(lib, 'ABI', None)} != {ABI}: stale build ignored, using the "
                  "Python core (run tools/build_core.py)", RuntimeWarning, stacklevel=1)
    lib = None

CORES = ("py", "cpp")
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
    """The core that actually runs for a configured value (``None`` = default)."""
    c = default_core() if core is None else core
    if c not in CORES:
        raise ValueError(f"unknown core {core!r} (expected one of {CORES})")
    return "cpp" if c == "cpp" and lib is not None else "py"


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
