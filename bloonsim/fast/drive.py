"""``Match.step`` through the full-tick C++ engine (``MatchConfig.core == "cpp_full"``).  [perf]

Each ``step(n)`` call imports the state into a ``Sim`` (when :func:`bridge.check_supported` accepts it), runs the
ticks in C++ in chunks that end at the digest ticks (``Match.digest_every``) and writes the state back **in place**
after every chunk, so ``Match.state`` is always the live state between calls. A tick the C++ engine cannot run
(an unsupported state, or a due action other than SendBloons / a Bloon power) runs on the Python engine; the next
supported tick goes back to C++. Results are bit-identical to ``core="py"`` (tests/fast/test_full_tick.py).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from bloonsim.fast import Unsupported, bridge

if TYPE_CHECKING:
    from bloonsim.match.match import Match


def step_full(m: "Match", n: int) -> None:
    ms = m.state
    gd = m.gd
    left = n
    every = m.digest_every or 0
    while left > 0 and ms.result is None:
        sim = None
        if bridge.check_supported(ms, gd) is None:
            try:
                sim = bridge.to_sim(ms, gd, check=False)
            except Unsupported:
                sim = None
        if sim is None:
            m._step_one()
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
            m._step_one()
            left -= 1
        elif code == 1:
            return
