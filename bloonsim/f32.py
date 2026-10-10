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


def add(a: float, b: float) -> float:
    return f32(a + b)


def sub(a: float, b: float) -> float:
    return f32(a - b)


def mul(a: float, b: float) -> float:
    return f32(a * b)


def div(a: float, b: float) -> float:
    return f32(a / b)


def mad(x: float, a: float, b: float) -> float:
    """Modifier pair application ``x*a + b`` with float32 rounding after each step."""
    return f32(f32(x * a) + b)
