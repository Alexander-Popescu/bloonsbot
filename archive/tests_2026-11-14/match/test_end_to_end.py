"""End to end: a whole headless match, two ScriptedPlayers with the ``meta`` strategy on park, powers on (Boosts
Only forced powers, the default loadout), played until a result or TICK_CAP ticks.

The Python reference run must reach a result. When the full-tick C++ engine is built (``bloonsim.fast.available()``)
the same match with ``MatchConfig.core = "cpp_full"`` must give the same ``state_digest`` every 600 ticks and the
same result. Slow: run with ``-m slow``.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.slow

MAP = "park"
STRATEGY = "meta"
SEED = 21
#: 60,000 ticks = 1000 s of game time; a match that has not ended by then gets the result "limit". On 2026-10-17
#: this match ended at tick 44,598 (round 32, player 0 wins on lives): about 1 min on py, 25 s on cpp_full.
TICK_CAP = 60_000
DIGEST_EVERY = 600


def play(gd, core: str):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.runner import PlayerSlot, run_headless_match
    from bloonsim.players.scripted import ScriptedPlayer, load_strategy

    strat = load_strategy(STRATEGY)
    cfg = MatchConfig(map_name=MAP, loadouts=(Loadout(tuple(strat.towers)), Loadout(tuple(strat.towers))),
                      seed=SEED, core=core)
    slots = tuple(PlayerSlot(ScriptedPlayer(load_strategy(STRATEGY), gd=gd), decision_period_ticks=6)
                  for _ in range(2))
    return run_headless_match(cfg, slots, gd, max_ticks=TICK_CAP, digest_every=DIGEST_EVERY)


@pytest.fixture(scope="module")
def py_match(gd):
    return play(gd, "py")


def test_py_match_reaches_a_result(py_match):
    r = py_match.result
    assert r is not None and r.tick <= TICK_CAP
    assert len(py_match.digests) >= r.tick // DIGEST_EVERY
    assert r.reason != "limit", f"no result within {TICK_CAP} ticks: {r}"


def test_cpp_full_matches_py(gd, py_match):
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    cc = play(gd, "cpp_full")
    diff = [t for t in sorted(set(py_match.digests) | set(cc.digests))
            if py_match.digests.get(t) != cc.digests.get(t)]
    assert diff == [], f"state_digest differs from tick {diff[0]} ({len(diff)} of {len(py_match.digests)})"
    assert cc.digest() == py_match.digest()
    assert cc.result == py_match.result
