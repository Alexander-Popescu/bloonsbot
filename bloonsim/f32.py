"""float32 arithmetic helpers.  [WS0]

The engine keeps positions, path distances, speeds, ranges, radii, bloon health and every timer in float32,
and computes on x86-64 SSE, so each operation rounds to float32 (ES §10). Cash, income and the match clock
are float64. To hit the same tick boundaries (e.g. whether a timer reaches 6.0 on tick 360 or 361), scalar
game-float arithmetic must round after **every** operation. Use these helpers, or numpy ``float32`` arrays
(numpy rounds each element-wise operation to float32 when every operand is float32; never mix in a Python
float without casting).
"""

from __future__ import annotations

import struct

_PACK = struct.Struct("<f")


def f32(x: float) -> float:
    """Round a Python float to the nearest float32 value (returned as a Python float)."""
    return _PACK.unpack(_PACK.pack(x))[0]


f32_reference = f32


def _use_c_f32() -> None:
    """[perf] ``bloonsim._ccore.f32``: the same rounding (``(float)x``, OverflowError like ``struct``), ~10x faster.
    Selected by ``bloonsim.core.PURE_FAST``."""
    global f32
    from bloonsim import core

    if core.PURE_FAST:
        f32 = core.lib.f32


_use_c_f32()


def add(a: float, b: float) -> float:
    return f32(a + b)


def sub(a: float, b: float) -> float:
    return f32(a - b)


def mul(a: float, b: float) -> float:
    return f32(a * b)


def div(a: float, b: float) -> float:
    return f32(a / b)


def world_add(v: float, d: float, o: float) -> float:
    """[tv2-ace] ``v + d`` for a side-local coordinate ``v`` whose game value lives in world coordinates (``v + o``,
    ``o`` the field origin): the game rounds the sum in world units. Taken there and moved back when the result is
    representable side-locally (``f32(w - o) + o == w``: the world value is at least ``|o|/2``, always on and near the
    field), else the side-local sum (far off-field the side frame cannot hold the game's value either way). Exact
    for both world values (before / after) on ``o``'s side of ``o/2``: then ``w - o`` loses no bits (Sterbenz)."""
    if not o:
        return f32(v + d)
    w0 = f32(v + o)
    w = f32(w0 + d)
    h = 0.5 * o
    if (o > 0.0 and w0 >= h and w >= h) or (o < 0.0 and w0 <= h and w <= h):
        return f32(w - o)
    return f32(v + d)


def mad(x: float, a: float, b: float) -> float:
    """Modifier pair application ``x*a + b`` with float32 rounding after each step."""
    return f32(f32(x * a) + b)
