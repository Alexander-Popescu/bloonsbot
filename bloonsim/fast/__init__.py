"""The full-tick C++ engine (``bloonsim._cfull``): the whole tick in C++ for fast rollouts.  [perf]

The Python engine (``bloonsim.engine`` / ``bloonsim.match``) stays the reference. This package moves a ``MatchState``
into the C++ state and back, bit for bit (``state_digest`` equal):

* :mod:`bloonsim.fast.static`: GameData -> the C++ static tables (compiled once per GameData);
* :mod:`bloonsim.fast.bridge`: ``MatchState`` <-> ``Sim`` (import, export in place), and the support check:
  a state the C++ engine cannot simulate yet (an entity, task or status type it does not model) is refused up front
  and runs on Python instead, never diverging silently;
* :mod:`bloonsim.fast.rollout`: :class:`~bloonsim.fast.rollout.Rollout`, a stepper for lookahead rollouts (C++ state,
  memcpy-style clone, cheap accessors, sends / Bloon Boost applied natively).

``MatchConfig.core = "cpp_full"`` runs a ``Match`` through this engine (with automatic fallback to Python for what it
does not support). Build: ``python tools/build_core.py`` (``--only full``). See docs/simulator/PERFORMANCE.md.
"""

from __future__ import annotations

from typing import Any

#: ABI of bloonsim/cpp/full this Python code calls; a stale build is ignored
ABI = 2

try:  # pragma: no cover - depends on the local build
    from bloonsim import _cfull as lib  # type: ignore[attr-defined]
except ImportError:  # not built
    lib = None  # type: ignore[assignment]
if lib is not None and getattr(lib, "ABI", None) != ABI:  # pragma: no cover
    import warnings

    warnings.warn(f"bloonsim._cfull ABI {getattr(lib, 'ABI', None)} != {ABI}: stale build ignored (run "
                  "tools/build_core.py)", RuntimeWarning, stacklevel=1)
    lib = None


def available() -> bool:
    """True when the full-tick extension is built and importable."""
    return lib is not None


class Unsupported(Exception):
    """The state holds something the C++ engine does not simulate yet (the reason is the message)."""


def lib_or_raise() -> Any:
    if lib is None:
        raise RuntimeError("bloonsim._cfull is not built (run tools/build_core.py)")
    return lib


def __getattr__(name: str) -> Any:
    if name == "Rollout":  # lazy: importing bloonsim.fast (bloonsim.core does) must not pull in the match layer
        import importlib

        return importlib.import_module("bloonsim.fast.rollout").Rollout
    raise AttributeError(name)
