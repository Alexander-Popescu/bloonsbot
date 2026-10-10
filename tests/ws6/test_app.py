"""The app loop headless (SDL dummy): pacing, end-to-end input through the window, CLI, replay recording."""

from __future__ import annotations

import pytest

from bloonsim.constants import DT
from bloonsim.match.actions import PlaceTower, SendBloons, UpgradeTower
from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.players.idle import IdlePlayer
from bloonsim.ui.app import FallbackPacer, UiOptions, main, run_ui
from bloonsim.ui.dev import FakeDriver
from bloonsim.ui.human import HumanPlayer

TOWERS = ("DartMonkey", "TackTower", "BananaFarm")


def test_fallback_pacer_mirrors_the_game_rule():
    p = FallbackPacer(dt=DT)
    assert p.ticks_due(0.25) == 6  # clamp: at most 6 ticks per frame at 1x, excess dropped
    assert p._carry == 0.0
    total = sum(p.ticks_due(1 / 60) for _ in range(600))
    assert 598 <= total <= 600
    fast = FallbackPacer(dt=DT, speed=8.0)
    assert fast.ticks_due(1 / 60) in (7, 8)
    assert fast.ticks_due(0.25) == 48
    paused = FallbackPacer(dt=DT, paused=True)
    assert paused.ticks_due(1.0) == 0


def test_window_end_to_end_with_dev_driver(pg, catalog, tmp_path):
    human, opp = HumanPlayer(), IdlePlayer()
    drv = FakeDriver(catalog, "park", (human, opp), (TOWERS, TOWERS))
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(TOWERS), Loadout(TOWERS)))
    seen: list = []

    def post_click(app, pos):
        pg.event.post(pg.event.Event(pg.MOUSEMOTION, pos=pos, rel=(0, 0), buttons=(0, 0, 0)))
        pg.event.post(pg.event.Event(pg.MOUSEBUTTONDOWN, pos=pos, button=1))

    def script(frame, app):
        obs = app.driver.observation()
        if frame == 2:
            post_click(app, app.hud.button("shop:DartMonkey", obs, app.ui).center)
        elif frame == 3:
            post_click(app, app.hud.transform.to_screen("left", 130, 160))
        elif frame == 5:
            post_click(app, app.hud.transform.to_screen("left", 130, 160))  # select it
        elif frame == 7:
            pg.event.post(pg.event.Event(pg.KEYDOWN, key=pg.K_PERIOD, mod=0, unicode="."))
        elif frame == 9:
            pg.event.post(pg.event.Event(pg.KEYDOWN, key=pg.K_SPACE, mod=0, unicode=" "))
        elif frame == 12:
            seen.append(app.driver.tick)
        elif frame == 20:
            seen.append(app.driver.tick)
            pg.event.post(pg.event.Event(pg.KEYDOWN, key=pg.K_SPACE, mod=0, unicode=" "))

    shot = tmp_path / "frame.png"
    ui = run_ui(cfg, opp, None, UiOptions(scale=2.0), driver=drv, catalog=catalog, max_frames=40,
                screenshot=str(shot), script=script)
    side = drv.match.sides[0]
    assert [t.type_name for t in side.towers] == ["DartMonkey"]
    assert (side.towers[0].x, side.towers[0].y) == (130.0, 160.0)
    assert (side.towers[0].p1, side.towers[0].p2) == (0, 1)
    assert ui.upgrade_orders == {side.towers[0].id: [1]}
    assert seen[0] == seen[1]  # paused: no ticks advanced
    assert shot.stat().st_size > 10000


def test_cli_dev_preview(pg, tmp_path):
    shot = tmp_path / "cli.png"
    rc = main(["--map", "park", "--opponent", "idle", "--dev", "--frames", "5", "--screenshot", str(shot),
               "--no-record"])
    assert rc == 0 and shot.is_file()


def test_cli_unknown_map(pg):
    assert main(["--map", "no_such_map", "--dev", "--frames", "1", "--no-record"]) == 2


def test_recording_player_stamps_like_the_runner(catalog):
    from bloonsim.players.replay import ReplayLog
    from bloonsim.ui.app import RecordingPlayer

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(TOWERS), Loadout(TOWERS)))
    log = ReplayLog(config=cfg, data_fingerprint="x")
    human = HumanPlayer()
    rec = RecordingPlayer(human, 0, log, reaction_delay_ticks=0)
    drv = FakeDriver(catalog, "park", (rec, IdlePlayer()), (TOWERS, TOWERS))
    human.push(PlaceTower("DartMonkey", 130, 160))
    drv.advance(3)
    human.push(SendBloons("RedGroup1"))
    human.push(UpgradeTower(2, 0))
    drv.advance(2)
    assert [(s.tick, s.player, s.seq, s.action) for s in log.actions] == [
        (0, 0, 0, PlaceTower("DartMonkey", 130, 160)), (3, 0, 1, SendBloons("RedGroup1")),
        (3, 0, 2, UpgradeTower(2, 0))]


def test_recorded_session_replays_to_the_same_digest(gd):
    """Needs WS5 (Match, drive, ReplayPlayer, state_digest); skips until they land."""
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive
    from bloonsim.match.snapshot import state_digest
    from bloonsim.players.replay import ReplayLog, ReplayPlayer
    from bloonsim.ui.app import MatchDriver, RecordingPlayer

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(TOWERS), Loadout(TOWERS)), seed=3)
    log = ReplayLog(config=cfg, data_fingerprint=gd.fingerprint)
    human = HumanPlayer()
    try:
        drv = MatchDriver(cfg, gd, (RecordingPlayer(human, 0, log), RecordingPlayer(IdlePlayer(), 1, log)),
                          human_index=0, log=log)
        human.push(PlaceTower("DartMonkey", 130, 160))
        drv.advance(400)
        human.push(SendBloons("RedGroup1"))
        drv.advance(400)
        final = state_digest(drv.match.state)
        m2 = Match.new(cfg, gd)
        slots = (PlayerSlot(ReplayPlayer(log, 0)), PlayerSlot(ReplayPlayer(log, 1)))
        for i, s in enumerate(slots):
            s.player.reset(drv.info(i))
        checked = 0
        for tick, digest in sorted(log.digests.items()):
            drive(m2, slots, tick - m2.tick)
            assert state_digest(m2.state) == digest, tick
            checked += 1
        drive(m2, slots, drv.match.tick - m2.tick)
        assert state_digest(m2.state) == final
        assert checked >= 10
    except NotImplementedError as e:
        pytest.skip(f"engine not available yet: {e}")
