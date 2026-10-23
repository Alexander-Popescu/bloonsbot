"""Watching a bot play (``python -m bloonsim.ui --bot search``): the match steps on a sim thread, the window only
reads what was published. Headless, a few seconds of match each."""

from __future__ import annotations

import time

import pytest

pytestmark = pytest.mark.needs_game_data


class _SlowIdle:
    """A player whose every decision takes ``delay`` wall seconds (a long think) and places nothing."""

    name = "slow"

    def __init__(self, delay: float) -> None:
        self.delay = delay
        self.calls = 0

    def reset(self, info) -> None:
        self.info = info

    def act(self, obs):
        self.calls += 1
        time.sleep(self.delay)
        return ()


def _config(gd):
    from bloonsim.match.config import Loadout, MatchConfig

    lo = Loadout(("DartMonkey", "TackTower", "BananaFarm"))
    return MatchConfig(map_name="park", loadouts=(lo, lo), seed=3)


def test_search_bot_against_scripted_inline(gd):
    """The decision player built by its one factory plays side 1 against the scripted meta player: ticks advance as
    asked, the bot's own actions are published with their apply tick, the window sees the bot's side."""
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.ui.botgame import bot_match

    d = bot_match(gd, opponent="scripted", bot_side=1, workers=0, threaded=False)
    try:
        assert isinstance(d.players[1], SearchPlayer) and d.players[1].decider is not None
        assert d.human_index == 1 and d.observation().player == 1
        for _ in range(30):
            d.advance(20)
        assert d.error is None, d.error
        assert d.tick == 600 and d.observation().tick == 600
        assert d.slots[0].decision_period_ticks == 6 and d.slots[0].reaction_delay_ticks == 0
        mine = [a for t, p, a in d.actions if p == 1]
        assert mine, "the bot placed or sent something in the first 10 s"
        assert all(t <= 600 for t, _p, _a in d.actions)
        assert d.map_side(1) == d.info(1).my_map_side
    finally:
        d.close()


def test_threaded_driver_never_blocks_the_frame(gd):
    """A 0.25 s decision runs on the sim thread: the frame's ``observation()`` returns at once, ``busy`` names the
    thinking player, and the sim catches up once the decision returns."""
    from bloonsim.ui.botgame import BotMatchDriver

    slow = _SlowIdle(0.25)
    from bloonsim.players.idle import IdlePlayer

    d = BotMatchDriver(_config(gd), gd, (slow, IdlePlayer()), view_index=0, threaded=True)
    try:
        d.start()
        d.advance(12)
        t0 = time.perf_counter()
        seen_busy = None
        while time.perf_counter() - t0 < 2.0:
            f0 = time.perf_counter()
            obs = d.observation()
            assert time.perf_counter() - f0 < 0.02  # the frame never waits for the decision
            assert obs is not None
            if d.busy is not None:
                seen_busy = d.busy
            if d.tick >= 12 and slow.calls >= 2:
                break
            time.sleep(0.01)
        assert seen_busy is not None and seen_busy[0] == 0
        assert d.wait_idle(5.0)
        assert d.tick == 12 and d.error is None
    finally:
        d.close()


def test_budget_is_capped(gd):
    from bloonsim.players.idle import IdlePlayer
    from bloonsim.ui.botgame import BotMatchDriver

    d = BotMatchDriver(_config(gd), gd, (IdlePlayer(), IdlePlayer()), threaded=True, max_backlog_ticks=30)
    try:
        d._ready = True  # not started: the budget only accumulates
        d._thread = object()  # type: ignore[assignment]
        for _ in range(10):
            d.advance(10)
        assert d._budget == 30
    finally:
        d._thread = None
        d.close()


def test_sim_thread_error_is_reported(gd):
    from bloonsim.players.idle import IdlePlayer
    from bloonsim.ui.botgame import BotMatchDriver

    class Boom(IdlePlayer):
        def act(self, obs):
            raise RuntimeError("boom in act")

    d = BotMatchDriver(_config(gd), gd, (Boom(), IdlePlayer()), threaded=False)
    d.advance(6)
    assert d.error is not None and "boom in act" in d.error
    assert d.over


def test_bot_game_record_replays_exactly(gd, tmp_path):
    """``--record`` on a bot game: the saved ReplayLog plays back with every digest equal."""
    from bloonsim.players.replay import ReplayLog, play_back
    from bloonsim.ui.app import save_replay
    from bloonsim.ui.botgame import bot_match

    d = bot_match(gd, opponent="scripted", workers=0, record=True, threaded=False)
    d.advance(420)
    d.close()
    path = save_replay(d, tmp_path / "bot.json")
    assert path is not None
    log = ReplayLog.load(path)
    assert log.end_tick == 420 and log.actions and log.digests
    m = play_back(log, gd)
    assert m.tick == 420


def test_cli_bot_headless(pg, tmp_path):
    """``python -m bloonsim.ui --bot search --opponent scripted`` end to end on the dummy video driver."""
    pytest.importorskip("bloonsim.data.gamedata")
    from bloonsim.ui.app import main

    shot = tmp_path / "bot.png"
    rc = main(["--bot", "search", "--opponent", "scripted", "--workers", "0", "--frames", "40", "--speed", "4",
               "--screenshot", str(shot), "--record", str(tmp_path / "bot.json")])
    assert rc == 0
    assert shot.exists() and (tmp_path / "bot.json").exists()


def test_cli_rejects_br_without_bot(pg):
    from bloonsim.ui.app import main

    assert main(["--opponent", "br", "--frames", "1"]) == 2
