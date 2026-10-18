"""``Match.step`` through the full-tick C++ engine (``MatchConfig.core == "cpp_full"``).  [perf]

Each ``step(n)`` call imports the state into a ``Sim`` (when :func:`bridge.check_supported` accepts it), runs the
ticks in C++ in chunks that end at the digest ticks (``Match.digest_every``) and writes the state back **in place**
after every chunk, so ``Match.state`` is always the live state between calls. A tick the C++ engine cannot run
(an unsupported state, or a due action other than SendBloons / a Bloon power) runs on the Python engine; the next
supported tick goes back to C++. Results are bit-identical to ``core="py"`` (tests/fast/test_full_tick.py).

Fallback accounting [C2/C5]: the ticks run on Python are counted per :class:`~bloonsim.fast.FallbackReason` in
``match.fallback_counts`` (:func:`fallback_counts`). A strict match (``match.require_native = True``, see
:func:`make_strict`, or ``BLOONSIM_REQUIRE_NATIVE=1``) raises :class:`~bloonsim.fast.NativeRequired` instead of
running such a tick.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from bloonsim.fast import FALLBACK_TICKS, FallbackReason, NativeRequired, Unsupported, bridge, strict_default

if TYPE_CHECKING:
    from bloonsim.match.match import Match


def fallback_counts(m: "Match") -> "Counter[FallbackReason]":
    """FallbackReason -> ticks this Match ran on Python inside ``step_full`` (created on first use)."""
    c = m.__dict__.get("fallback_counts")
    if c is None:
        c = m.__dict__["fallback_counts"] = Counter()
    return c


def is_strict(m: "Match") -> bool:
    v = m.__dict__.get("require_native")
    return strict_default() if v is None else bool(v)


def make_strict(m: "Match") -> "Match":
    """Make ``m`` strict: every ``step`` must run on the C++ engine. Raises :class:`NativeRequired` right away when
    ``m`` would not even reach the full-tick engine (extension missing / stale, ``core`` not ``cpp_full``, phase
    overrides, Sandbox or spectator config)."""
    from bloonsim import fast

    fast.require_extension()
    if not m._full_tick():
        cfg = m.state.config
        why = bridge.config_reason(cfg, m.gd)
        if why is None:
            what = "phase overrides" if m.phase_overrides else f"MatchConfig.core={getattr(cfg, 'core', None)!r}"
            why = FallbackReason("disabled", f"{what}: Match.step does not use the full-tick engine")
        raise NativeRequired(why, tick=m.tick)
    m.require_native = True  # type: ignore[attr-defined]
    return m


def _python_tick(m: "Match", why: FallbackReason, strict: bool, counts: "Counter[FallbackReason]") -> None:
    if strict:
        raise NativeRequired(why, tick=m.state.tick)
    m._step_one()
    counts[why.counted()] += 1
    FALLBACK_TICKS[why.kind] += 1


def step_full(m: "Match", n: int, *, require_native: bool | None = None) -> None:
    ms = m.state
    gd = m.gd
    left = n
    every = m.digest_every or 0
    strict = is_strict(m) if require_native is None else bool(require_native)
    counts = fallback_counts(m)
    while left > 0 and ms.result is None:
        sim = None
        why = bridge.check_supported(ms, gd)
        if why is None:
            try:
                sim = bridge.to_sim(ms, gd, check=False)
            except Unsupported as e:
                sim = None
                why = e.reason
        if sim is None:
            _python_tick(m, why, strict, counts)
            left -= 1
            continue
        code = 0
        while left > 0:
            chunk = left
            if every:
                chunk = min(chunk, every - sim.tick % every)
            ran, code = sim.step(chunk)
            left -= ran
            if ran:
                bridge.export_into(sim, ms)
                sim.clear_log()
                m._record_digest()
            if code != 0:
                break
        if code == 2:  # a due action the C++ engine does not apply: this tick runs on Python
            _python_tick(m, bridge.due_action_reason(ms, gd), strict, counts)
            left -= 1
        elif code == 1:
            return
