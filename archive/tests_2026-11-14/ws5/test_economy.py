"""Start values, income cadence, income clamps, lives and game over (WORK_BREAKDOWN §2 WS5)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.engine.phases import StepContext
from bloonsim.match import economy
from bloonsim.match.events import EventKind

from . import _fakes


def test_start_values(new_match):
    m = new_match()
    for p in m.state.players:
        assert (p.cash, p.income, p.lives) == (650.0, 250.0, 150)
        assert [t.power for t in p.powers] == list(_fakes.FORCED)
    assert m.state.data_fingerprint == "fake-ws5"
    assert m.state.events.events[0].kind is EventKind.MATCH_STARTED


def test_power_trackers_fallback_start_half_charged(new_match):
    """ES §9.1 (used until WS4's init_trackers lands): boosts start at 15/30, RHS ready at once."""
    m = new_match()
    el = {t.power: t.elapsed for t in m.state.players[0].powers}
    assert el == {"TowerPower_Boost": 15.0, "BloonPower_Boost": 15.0, "TrackPower_RedHotSpikes": 0.0}
    assert all(t.max_uses == 3 and t.uses == 0 for t in m.state.players[0].powers)


def test_income_pays_on_tick_360_multiples(new_match):
    m = new_match()
    paid_ticks = []
    for _ in range(3600):
        before = m.state.players[0].cash
        m.step()
        if m.state.players[0].cash != before:
            paid_ticks.append(m.tick - 1)  # the tick that just ran
    assert paid_ticks[:3] == [359, 719, 1079]  # 0-based tick index; i.e. the 360th, 720th, 1080th tick
    assert len(paid_ticks) == 10


def test_cash_after_tick_360_and_3600(new_match):
    m = new_match()
    m.step(359)
    assert m.state.players[0].cash == 650.0
    m.step(1)
    assert m.state.players[0].cash == 900.0 and m.state.players[1].cash == 900.0
    m.step(3600 - 360)
    assert m.state.players[0].cash == 3150.0 and m.state.players[1].cash == 3150.0


def test_income_timer_is_float32_with_remainder(new_match):
    m = new_match()
    m.step(360)
    # the float32 accumulator crossed 6.0 by a small remainder that is carried
    assert 0.0 <= m.state.players[0].income_timer < m.dt


def _ctx(ms, slot=0):
    return StepContext(ms=ms, gd=None, tick=ms.tick, slot=slot)  # type: ignore[arg-type]


def test_update_income_clamps(new_match, fgd):
    m = new_match()
    ms = m.state
    economy.update_income(ms, fgd, _ctx(ms), 0, -1000.0)
    assert ms.players[0].income == 0.0
    economy.update_income(ms, fgd, _ctx(ms), 0, 51.7)
    assert ms.players[0].income == pytest.approx(51.7)
    capped = _fakes.make_gd(max_give_cash_amount=300.0)
    economy.update_income(ms, capped, _ctx(ms), 0, 1000.0)
    assert ms.players[0].income == 300.0
    # MaxGiveCashAmount -1 = no cap
    economy.update_income(ms, fgd, _ctx(ms), 0, 10_000.0)
    assert ms.players[0].income == 10_300.0


def test_spend_and_add_cash(new_match):
    m = new_match()
    ms = m.state
    assert economy.spend(ms, _ctx(ms), 0, 650.0) and ms.players[0].cash == 0.0
    assert not economy.spend(ms, _ctx(ms), 0, 0.01) and ms.players[0].cash == 0.0
    assert economy.add_cash(ms, _ctx(ms), 0, 92.4, economy.CashSource.SELL) == 92.4
    kinds = [e.kind for e in ms.events.events]
    assert EventKind.CASH_CHANGED in kinds


def test_lose_lives_game_over_and_end_check(new_match):
    m = new_match()
    ms = m.state
    economy.lose_lives(ms, _ctx(ms), 1, 149)
    assert ms.players[1].lives == 1 and not ms.players[1].game_over
    economy.lose_lives(ms, _ctx(ms), 1, 5)
    # [WS9] CGame::ApplyPlayerDamage 0x100216f87-0x100216fd3: lives <= 0 are set to 0
    assert ms.players[1].game_over and ms.players[1].lives == 0
    m.step()
    assert m.result is not None and m.result.winner == 0 and m.result.reason == "lives"
    assert ms.events.events[-1].kind is EventKind.MATCH_ENDED
    t = m.tick
    m.step(10)  # no more steps once the match is over
    assert m.tick == t


def test_both_dead(new_match):
    m = new_match()
    ms = m.state
    for p in (0, 1):
        economy.lose_lives(ms, _ctx(ms, p), p, 150)
    m.step()
    assert m.result.reason == "both_dead" and m.result.winner is None


def test_game_over_player_stops_income(new_match):
    m = new_match()
    ms = m.state
    ms.players[1].game_over = True
    ctx = StepContext(ms=ms, gd=m.gd, tick=0, slot=1)
    for _ in range(400):
        economy.process_income(ms, m.gd, ctx)
    assert ms.players[1].cash == 650.0 and ms.players[1].income_timer == 0.0


def test_lose_lives_posts_lives_message(new_match):
    m = new_match()
    ms = m.state
    economy.lose_lives(ms, _ctx(ms), 0, 7)
    assert ms.players[1].synced_opponent_lives is None
    m.step()  # the post was stamped "during tick 0", so tick 0 cannot deliver it
    assert ms.players[1].synced_opponent_lives is None
    m.step()
    assert ms.players[1].synced_opponent_lives == 143


def test_lose_lives_works_without_gamedata(new_match):
    """WS2 calls the seam from the BLOONS phase; it needs no GameData."""
    m = new_match()
    ctx = StepContext(ms=m.state, gd=SimpleNamespace(), tick=0, slot=0)  # type: ignore[arg-type]
    economy.lose_lives(m.state, ctx, 0, 1)
    assert m.state.players[0].lives == 149


def _ticks_until(threshold: float) -> int:
    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    t, n = 0.0, 0
    while not t >= f32(threshold):
        t, n = f32(t + DT), n + 1
    return n


def test_net_tick_every_two_seconds(new_match):
    n = _ticks_until(2.0)  # float32 accumulation: 121 increments (6.0 s takes exactly 360)
    assert n == 121
    m = new_match()
    m.step(n)  # the net tick is posted in the n-th tick ...
    assert m.state.players[1].synced_opponent_cash is None
    m.step(1)  # ... and delivered in the next one
    assert m.state.players[1].synced_opponent_cash == 650.0
    assert m.state.players[0].synced_opponent_income == 250.0
