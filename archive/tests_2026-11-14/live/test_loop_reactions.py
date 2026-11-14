"""[dec-reactions] The loop's reaction to the enactor's results (enactment overhaul A5).

* every result (every status) reaches the player (``LivePlayer.note_results`` -> ``SearchPlayer.enact_results``
  before its next act): the decision side's failure memory (``decision.player.EnactMemory``,
  tests/decision/test_enact_reactions.py) picks the alternative;
* the loop submits nothing once the enactor is disarmed (a ``dropped: disarmed`` result or its ``disarmed``), the
  match is over, our lives or the opponent's are 0, or ``stop_fn`` holds (the opponent-disconnected dialog): the row's
  ``stopped``, one note per cause;
* E10 match 3 (``game_data/live_sessions/e10_match3``, skipped when the session data is absent): its observations
  replayed with a fake enactor that fails every placement: attempt 1 Bloonchipper at (112,214) as live, attempt 2 the
  same tower at another spot, attempt 3 another tower, then sends (not the same click) before any further placement;
  no (tower, spot) twice; no decision error (the threat thinks on, deferred). Live, the same spot was clicked four
  times per tower;
* the dry chain (``live.run replay``) on match 3: its placements never land in the trace; no (tower, spot) is emitted
  more than twice (the dry-run ok is no evidence, the pending timeout without the tower in the State is a failure).
"""

from __future__ import annotations

import collections
import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.live import enact as E
from bloonsim.match import actions as A
from tests.live.test_loop import _feed, export  # noqa: F401 - the synthetic park trace (module fixture)

MATCH3 = (Path(__file__).resolve().parents[2] / "game_data" / "live_sessions" / "e10_match3" / "traces" / "validation"
          / "btdb_20261103_231025_concrete_alley_Arena_m1.btrace")
if not MATCH3.is_file():  # a worktree: the session data lives in the main checkout only
    MATCH3 = Path(__file__).resolve().parents[4] / MATCH3.relative_to(Path(__file__).resolve().parents[2])
#: the live preset of match 3 (its decision log's header: preset default, behaviour pro)
LIVE_PRESET = "default,behaviour=pro"


class _Scripted:
    """A decision side that issues ``actions(req)`` every decision and records the results handed to it."""

    def __init__(self, actions):
        self.actions = actions
        self.reqs = []
        self.noted = []

    def decide(self, req):
        self.reqs.append(req)
        return list(self.actions(req)), {}

    def note_results(self, results):
        self.noted.extend(results)


def _loop(gd, export, player, enactor, **kw):
    from bloonsim.live.loop import LiveLoop

    feed, clock = _feed(gd, export, fast=True, speed=2.0)
    if isinstance(enactor, E.FakeEnactor):
        enactor.clock = clock
    return LiveLoop(feed, player, enactor, clock, realtime=False, warm_up=False, screen_probe=False, **kw)


def test_stop_reason_lives_and_match_over():
    from bloonsim.live.loop import LiveLoop

    loop = LiveLoop(SimpleNamespace(clock=lambda: 0.0), SimpleNamespace(), E.FakeEnactor(threaded=False),
                    realtime=False, warm_up=False, screen_probe=False)

    def obs(me=150, opp=150, over=False):
        return SimpleNamespace(match_over=over, me=SimpleNamespace(lives=me), opponent=SimpleNamespace(lives=opp))

    assert loop._stop_reason(obs()) is None
    assert loop._stop_reason(obs(me=0)) == "our lives are 0"
    assert loop._stop_reason(obs(opp=0)) == "the opponent's lives are 0"
    assert loop._stop_reason(obs(over=True)) == "the match is over"
    assert loop._stop_reason(obs(opp=None)) is None, "hidden opponent lives: no stop"
    loop.enactor.disarmed = "rate cap"
    assert loop._stop_reason(obs()) == "the enactor is disarmed: rate cap"


# ------------------------------------------------------------------------------------------------------------------
# E10 match 3
# ------------------------------------------------------------------------------------------------------------------
def _match3_replay(gd, *, max_ticks):
    from bloonsim.live.loop import LiveLoop, make_search_player, replay_feed
    from bloonsim.match.match import match_info
    from bloonsim.players.scripted import SPOT_MARGIN_PX

    feed, clock, slot = replay_feed(str(MATCH3), fast=True)
    ov = {"react_stamp_ticks": int(feed.decision_kwargs()["react_stamp_ticks"])}
    said: list[str] = []
    lp = make_search_player(feed.importer.gd, slot, match_info(feed.importer.ms, feed.importer.gd, slot),
                            preset_name=LIVE_PRESET, workers=0, clock=clock, overrides=ov, think_mode="deferred",
                            spot_margin=SPOT_MARGIN_PX, echo=said.append)
    fake = E.FakeEnactor(lambda a: ("failed", "verify failed: tower_placed (fake)")
                         if isinstance(a, A.PlaceTower) else "ok", clock=clock, threaded=False)
    loop = LiveLoop(feed, lp, fake, clock, realtime=False, period_ticks=60, screen_probe=False)  # live: ~1 s
    try:
        summ = loop.run(max_ticks=max_ticks)
    finally:
        if lp.forks is not None:
            lp.forks.close()
    return [t.action for t in fake.submitted], summ, lp, said
