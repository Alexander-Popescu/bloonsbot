"""End-to-end WS4 acceptance that needs WS1/WS2/WS3/WS5 code (skipped until those land).  [WS4]

* Red Hot Spikes: 25 reds -> 20 pop, 5 pass; a pile with pierce left survives a round change; a Ceramic on the
  pile spends pierce every tick it overlaps (Continual, ES §9.4)."""

from __future__ import annotations

import pytest

from bloonsim.match.actions import ActivatePower
from bloonsim.match.config import Loadout, MatchConfig

pytestmark = pytest.mark.needs_game_data

RHS = "TrackPower_RedHotSpikes"


def _need(fn):  # noqa: ANN001
    try:
        return fn()
    except NotImplementedError as e:
        pytest.skip(f"upstream workstream not merged: {e}")


def _match(gd):  # noqa: ANN001
    from bloonsim.match.match import Match

    lo = Loadout(("DartMonkey", "BananaFarm", "MonkeyVillage"))
    return _need(lambda: Match.new(MatchConfig(map_name="park", loadouts=(lo, lo)), gd))


def _pile(m, gd):  # noqa: ANN001
    """Place RHS mid-way along player 0's send route; return the pile projectile."""
    side = m.state.sides[0]
    route = _need(lambda: gd.map("park").sides[side.map_side].sent_route())
    x, y = route.points[len(route.points) // 2]
    _need(lambda: m.submit(0, [ActivatePower(RHS, x, y)]))
    _need(lambda: m.step())
    piles = [t for t in side.tasks.values() if t.kind == "projectile" and t.alive]
    assert len(piles) == 1 and piles[0].pierce_left == 20
    return piles[0]


def _spawn(m, gd, kind, n):  # noqa: ANN001
    from bloonsim.engine.bloons import add_bloon
    from bloonsim.engine.phases import StepContext

    ctx = StepContext(ms=m.state, gd=gd, tick=m.state.tick, slot=0)
    return [_need(lambda: add_bloon(m.state.sides[0], gd, ctx, kind, sent=True, camo=False, regrow=False))
            for _ in range(n)]


def test_rhs_25_reds_20_pop_5_pass(gd):
    m = _match(gd)
    pile = _pile(m, gd)
    lives = m.state.players[0].lives
    _spawn(m, gd, "Red", 25)
    for _ in range(3000):
        _need(lambda: m.step())
        b = m.state.sides[0].bloons
        if not b.sent[:b.n].any():  # natural rounds keep spawning; stop once the sent Reds are gone
            break
    assert not pile.alive and pile.pierce_left <= 0
    assert lives - m.state.players[0].lives == 5


def test_rhs_pile_survives_round_change(gd):
    m = _match(gd)
    pile = _pile(m, gd)
    r0 = m.state.round.current
    _need(lambda: m.run_until(round_start=r0 + 1, max_ticks=20000))
    assert pile.alive and pile.id in m.state.sides[0].tasks


def test_rhs_ceramic_spends_pierce_every_tick(gd):
    m = _match(gd)
    pile = _pile(m, gd)
    _spawn(m, gd, "Ceramic", 1)
    spent_ticks = 0
    for _ in range(3000):
        before = pile.pierce_left
        _need(lambda: m.step())
        if pile.pierce_left < before:
            spent_ticks += 1
        if not pile.alive or m.state.sides[0].bloons.n == 0:
            break
    # Continual collision: one pierce per overlapping bloon per tick, so a Ceramic sitting on the pile for k ticks
    # spends k pierce (a Once projectile would spend 1 per bloon).
    assert spent_ticks >= 2 and 20 - max(pile.pierce_left, 0) >= spent_ticks
