"""The replay viewer (``python -m bloonsim.ui --replay FILE``): a ReplayLog or a positions Stream re-simulated
exactly, stepped and seeked by round, headless."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.needs_game_data

TICKS = 2700  # 45 s: rounds 1 and 2 and the start of round 3


@pytest.fixture(scope="module")
def recorded(gd, tmp_path_factory):
    """A scripted-vs-scripted game of 45 s, recorded with digests: (ReplayLog path, Stream pickle path, the final
    digest, the digest at every 300 ticks)."""
    from bloonsim.decision.positions import Stream, write_streams
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.ui.app import save_replay
    from bloonsim.ui.botgame import BotMatchDriver, loadout_of, make_opponent, native_core

    a, b = make_opponent("scripted", gd), make_opponent("scripted", gd)
    cfg = native_core(MatchConfig(map_name="park", loadouts=(Loadout(loadout_of(a)), Loadout(loadout_of(b))),
                                  seed=5))
    d = BotMatchDriver(cfg, gd, (a, b), record=True, threaded=False)
    digests = {}
    for _ in range(TICKS // 300):
        d.advance(300)
        digests[d.match.tick] = d.match.digest()
    d.close()
    tmp = tmp_path_factory.mktemp("replays")
    path = save_replay(d, tmp / "game.json")
    m = d.match
    stream = Stream(config=cfg, tag="test", actions=tuple((sa.tick, sa.player, sa.action) for _t, sa in m.action_log),
                    end_tick=m.tick, end_round=int(m.state.round.current))
    spath = write_streams(tmp / "game.streams.pkl", [stream])
    return path, spath, m.digest(), digests, len(m.action_log)


def _run(d, n: int, step: int = 37) -> None:
    while n > 0 and not d.over:
        d.advance(min(step, n))
        n -= step


@pytest.mark.parametrize("kind", ["replaylog", "stream"])
def test_replay_reproduces_the_game(gd, recorded, kind):
    from bloonsim.ui.replay import ReplayDriver, load_replay

    path, spath, final, digests, n_actions = recorded
    src = load_replay(path if kind == "replaylog" else spath)
    assert src.kind == kind and len(src.entries) == n_actions and src.end_tick == TICKS
    d = ReplayDriver(src, gd, view_index=1, threaded=False)
    seen = {}
    while not d.over:
        d.advance(50)
        if d.match.tick in digests:
            seen[d.match.tick] = d.match.digest()
    assert d.error is None, d.error
    assert d.tick == TICKS and d.over
    assert d.match.digest() == final
    assert seen == {t: v for t, v in digests.items() if t in seen} and len(seen) >= 3
    assert d.observation().player == 1


def test_actions_are_published_ahead_for_the_cursor(gd, recorded):
    from bloonsim.ui.replay import LOOKAHEAD_TICKS, ReplayDriver, load_replay

    src = load_replay(recorded[0])
    d = ReplayDriver(src, gd, threaded=False)
    d.advance(1)
    want = [(e[2], e[1], e[3]) for e in src.entries if e[2] <= d.tick + LOOKAHEAD_TICKS]
    assert d.actions == want
    later = next(e for e in src.entries if e[2] > 200)
    _run(d, later[2] - 60 - d.tick)
    assert d.tick < later[2] and (later[2], later[1], later[3]) in d.actions  # known before it happens


def test_seek_by_round(gd, recorded):
    from bloonsim.ui.replay import ReplayDriver, load_replay

    path, _s, final, digests, _n = recorded
    d = ReplayDriver(load_replay(path), gd, threaded=False)
    r0 = d.observation().round
    g0 = d.generation
    d.request(("next",))
    assert d.observation().round == r0 + 1 and d.generation == g0 + 1
    start = d.round_starts[r0 + 1]
    assert d.tick == start
    d.request(("next",))
    r2 = d.observation().round
    assert r2 == r0 + 2
    at_r2 = d.match.digest()
    d.request(("prev",))  # at a round start: the previous round
    assert d.observation().round == r0 + 1 and d.tick == start
    d.request(("round", r2))  # a known round start: re-run from the start to it, identical state
    assert d.match.digest() == at_r2
    d.request(("restart",))
    assert d.tick == 0 and d.generation == g0 + 5
    assert all(t <= 90 for t, _p, _a in d.actions)  # only the actions ahead of the new clock are published again
    _run(d, TICKS + 100)
    assert d.match.digest() == final  # a seek never changes the game


def test_threaded_replay_seeks_without_blocking(gd, recorded):
    from bloonsim.ui.replay import ReplayDriver, load_replay

    d = ReplayDriver(load_replay(recorded[0]), gd, threaded=True)
    try:
        r0 = d.observation().round
        d.start()
        d.request(("next",))
        assert d.wait_idle(20.0)
        assert d.observation().round == r0 + 1 and d.tick == d.round_starts[r0 + 1] > 0 and d.error is None
        d.request(("restart",))
        assert d.wait_idle(20.0)
        assert d.tick == 0
    finally:
        d.close()


def test_load_replay_rejects_other_files(tmp_path):
    import pickle

    from bloonsim.ui.replay import load_replay

    p = tmp_path / "x.pkl"
    p.write_bytes(pickle.dumps([1, 2]))
    with pytest.raises(ValueError):
        load_replay(p)
    with pytest.raises(ValueError):
        load_replay(p, stream=5)


def test_cli_replay_of_a_bot_game(pg, tmp_path):
    """``--bot --record`` then ``--replay`` on its file (with the decision log beside it) end to end."""
    from bloonsim.ui.app import main

    rec = tmp_path / "bot.json"
    assert main(["--bot", "search", "--opponent", "scripted", "--workers", "0", "--frames", "60", "--speed", "8",
                 "--record", str(rec)]) == 0
    assert rec.exists() and (tmp_path / "bot.decisions.jsonl").exists()
    shot = tmp_path / "replay.png"
    assert main(["--replay", str(rec), "--frames", "30", "--speed", "4", "--screenshot", str(shot)]) == 0
    assert shot.exists()
    assert main(["--replay", str(tmp_path / "missing.json"), "--frames", "1"]) == 2
