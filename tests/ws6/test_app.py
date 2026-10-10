"""The app loop headless (SDL dummy): the window on a real WS5 Match, the dev preview, the CLI, replays."""

from __future__ import annotations

import pytest

from bloonsim.match.actions import ActivatePower, PlaceTower, SendBloons, UpgradeTower
from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.players.idle import IdlePlayer
from bloonsim.ui.app import MatchDriver, UiOptions, main, run_ui
from bloonsim.ui.dev import FakeDriver
from bloonsim.ui.human import HumanPlayer

TOWERS = ("DartMonkey", "TackTower", "BananaFarm")


def _post_click(pg, pos):
    pg.event.post(pg.event.Event(pg.MOUSEMOTION, pos=pos, rel=(0, 0), buttons=(0, 0, 0)))
    pg.event.post(pg.event.Event(pg.MOUSEBUTTONDOWN, pos=pos, button=1))


@pytest.fixture()
def ws5_fakes(monkeypatch):
    """WS5's stand-ins for the unmerged engine seams (tests/ws5/_fakes.py): a small hand-built GameData, round
    timers / sent-wave spawning, inert towers. They only give the real Match something to move."""
    fakes = pytest.importorskip("ws5._fakes")
    from bloonsim.engine import placement, spawning, towers

    monkeypatch.setattr(spawning, "enqueue_sent_wave", fakes.fake_enqueue_sent_wave)
    for name, fn in fakes.TOWER_FAKES:
        monkeypatch.setattr(towers, name, fn)
    monkeypatch.setattr(placement, "can_place", fakes.fake_can_place)
    return fakes


def test_window_on_a_real_match_and_replay(pg, catalog, ws5_fakes, tmp_path):
    """Clicks in the window reach a real WS5 Match through Player/drive; the recorded session replays to the
    same digests."""
    from bloonsim.players.replay import ReplayLog, play_back

    gd = ws5_fakes.make_gd()
    loadout = ("DartMonkey", "TackTower", "BombTower")
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(loadout), Loadout(loadout)), seed=1)
    human = HumanPlayer()
    drv = MatchDriver(cfg, gd, (human, IdlePlayer()), match_options=ws5_fakes.MATCH_OPTIONS)
    marks: dict[str, object] = {}

    def script(frame, app):
        obs = app.driver.observation()
        if frame == 2:
            _post_click(pg, app.hud.button("shop:DartMonkey", obs, app.ui).center)
        elif frame == 3:
            _post_click(pg, app.hud.transform.to_screen("left", 130, 160))
        elif frame == 6:
            _post_click(pg, app.hud.transform.to_screen("left", 130, 160))  # select it
        elif frame == 8:
            pg.event.post(pg.event.Event(pg.KEYDOWN, key=pg.K_PERIOD, mod=0, unicode="."))
        elif frame == 125:  # 8x: tick ~1000, round 2 (fake round flow) -> RedGroup1 unlocked, boosts ready
            marks["round"] = obs.round
            _post_click(pg, app.hud.button("send:RedGroup1", obs, app.ui).center)
            pg.event.post(pg.event.Event(pg.KEYDOWN, key=pg.K_5, mod=0, unicode="5"))

    replay = tmp_path / "session.json"
    shot = tmp_path / "real.png"
    ui = run_ui(cfg, IdlePlayer(), gd, UiOptions(scale=2.0, speed=8.0, record_replay=str(replay)), driver=drv,
                catalog=catalog, max_frames=140, screenshot=str(shot), script=script)
    assert marks["round"] >= 2
    mine = [sa.action for _, sa in drv.match.action_log if sa.player == 0]
    assert mine == [PlaceTower("DartMonkey", 130.0, 160.0), UpgradeTower(next(iter(drv.match.state.sides[0].towers)), 1),
                    SendBloons("RedGroup1"), ActivatePower("TowerPower_Boost")]
    ms = drv.match.state
    t = next(iter(ms.sides[0].towers.values()))
    assert (t.x, t.y, t.upgrade_seq) == (130.0, 160.0, (1,))
    assert ms.players[0].income == pytest.approx(251.0)  # RedGroup1: +1 eco
    assert ui.upgrade_orders == {t.id: [1]}
    assert shot.stat().st_size > 10000
    # the session file replays exactly
    log = ReplayLog.load(replay)
    assert len(log.digests) >= 10 and log.end_tick == drv.match.tick
    m2 = play_back(log, gd, **ws5_fakes.MATCH_OPTIONS)
    assert m2.digest() == drv.match.digest()


def test_window_end_to_end_with_dev_driver(pg, catalog, tmp_path):
    human, opp = HumanPlayer(), IdlePlayer()
    drv = FakeDriver(catalog, "park", (human, opp), (TOWERS, TOWERS))
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(TOWERS), Loadout(TOWERS)))
    seen: list = []

    def script(frame, app):
        obs = app.driver.observation()
        if frame == 2:
            _post_click(pg, app.hud.button("shop:DartMonkey", obs, app.ui).center)
        elif frame == 3:
            _post_click(pg, app.hud.transform.to_screen("left", 130, 160))
        elif frame == 5:
            _post_click(pg, app.hud.transform.to_screen("left", 130, 160))  # select it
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
