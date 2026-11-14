"""Parallel what-ifs, replays and the CLI (WORK_BREAKDOWN §2 WS5 "Parallel", "Replay")."""

from __future__ import annotations

import pytest

from bloonsim.match.actions import SendBloons, StampedAction
from bloonsim.match.config import Loadout, MatchConfig, Visibility, VisibilityConfig
from bloonsim.match.parallel import WhatIfJob, run_what_ifs
from bloonsim.match.runner import PlayerSlot, run_headless_match
from bloonsim.match.snapshot import to_bytes
from bloonsim.players.replay import ReplayLog, ReplayPlayer, play_back
from bloonsim.unknowns import UnknownsConfig

from . import _fakes
from .test_runner import ScriptPlayer


def _jobs(new_match):  # noqa: ANN001
    m = new_match()
    m.run_until(tick=1000)  # round 2 (fake rounds)
    base = to_bytes(m.state)
    t = m.tick
    jobs = []
    for k, name in enumerate(("RedGroup1", "BlueSpaced1", "RedGroup1", "RedGroup1")):
        acts = tuple(StampedAction(tick=t + 5 * j, player=k % 2, seq=10_000 + j, action=SendBloons(name))
                     for j in range(k + 1))
        jobs.append(WhatIfJob(state_bytes=base, actions=acts, horizon_ticks=200 + 50 * k,
                              stop_on_first_leak=(k == 3), tag=f"job{k}"))
    return jobs


def test_what_ifs_inline(new_match, fgd):
    jobs = _jobs(new_match)
    res = run_what_ifs(jobs, workers=0, gd=fgd, match_options=_fakes.MATCH_OPTIONS)
    assert [r.tag for r in res] == ["job0", "job1", "job2", "job3"]
    assert res[0].lives_lost == (0, 8) and res[0].first_leak_tick[1] is not None
    assert res[1].lives_lost[0] > 0 and res[1].lives_lost[1] == 0
    assert res[3].extra["ticks_run"] < 350  # stopped on the first leak
    assert res[3].lives_lost == (1, 0)  # job3's sends come from player 1


def test_what_ifs_workers_2_equals_inline(new_match, fgd):
    jobs = _jobs(new_match)
    inline = run_what_ifs(jobs, workers=0, gd=fgd, match_options=_fakes.MATCH_OPTIONS)
    pooled = run_what_ifs(jobs, workers=2, gd=fgd, match_options=_fakes.MATCH_OPTIONS, setup="ws5._fakes:install")
    assert pooled == inline


def test_what_ifs_empty():
    assert run_what_ifs([], workers=2) == []


# ---- replays ----

def _recorded(fgd, fakes, delay: int, tmp_path=None):  # noqa: ANN001
    vis = VisibilityConfig(opponent_cash=Visibility.NET_SYNCED)
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(("DartMonkey",)),) * 2, seed=9, max_ticks=2000,
                      visibility=(vis, vis), unknowns=UnknownsConfig(network_latency_s=0.1))
    p0 = ScriptPlayer({1000: [SendBloons("RedGroup1")], 1200: [SendBloons("RedGroup1"), SendBloons("BlueSpaced1")]})
    p1 = ScriptPlayer({1100: [SendBloons("BlueSpaced1")], 1600: [SendBloons("BlueGroup1")]})
    slots = (PlayerSlot(p0, reaction_delay_ticks=delay), PlayerSlot(p1, decision_period_ticks=4))
    return run_headless_match(cfg, slots, fgd, digest_every=60, **fakes)


def test_replay_reproduces_every_digest(fgd, fakes, tmp_path):
    m = _recorded(fgd, fakes, delay=7)
    log = ReplayLog.from_match(m)
    assert len(log.digests) >= 30 and len(log.actions) == 5
    path = tmp_path / "r.json"
    log.save(path)
    loaded = ReplayLog.load(path)
    assert loaded.config == log.config and loaded.actions == log.actions and loaded.digests == log.digests
    back = play_back(loaded, fgd, **fakes)
    assert back.digest() == m.digest() and back.tick == m.tick
    assert back.digests == m.digests


def test_replay_detects_divergence(fgd, fakes):
    m = _recorded(fgd, fakes, delay=0)
    log = ReplayLog.from_match(m)
    log.digests[600] = "0" * 64
    with pytest.raises(AssertionError, match="tick 600"):
        play_back(log, fgd, **fakes)


def test_replay_player_with_zero_delay(fgd, fakes):
    from bloonsim.match.match import Match
    from bloonsim.match.runner import drive, start_players

    m = _recorded(fgd, fakes, delay=0)
    log = ReplayLog.from_match(m)
    r = Match.new(log.config, fgd, digest_every=60, **fakes)
    slots = (PlayerSlot(ReplayPlayer(log, 0)), PlayerSlot(ReplayPlayer(log, 1)))
    start_players(r, slots)
    drive(r, slots, 10_000)
    assert r.digests == log.digests


def test_replay_rejects_other_data(fgd, fakes):
    m = _recorded(fgd, fakes, delay=0)
    log = ReplayLog.from_match(m)
    with pytest.raises(ValueError):
        play_back(log, _fakes.make_gd(fingerprint="other"), **fakes)


# ---- CLI ----

def test_cli_runs_records_and_replays(monkeypatch, fgd, tmp_path, capsys):
    import bloonsim.data.gamedata as gdm
    from bloonsim.__main__ import main

    monkeypatch.setattr(gdm, "load_game_data", lambda *a, **k: fgd)
    rec = tmp_path / "cli.json"
    assert main(["--p0", "idle", "--p1", "idle", "--max-ticks", "300", "--seed", "3", "--record", str(rec)]) == 0
    out = capsys.readouterr().out
    assert "reason='limit'" in out and "digest:" in out and "unimplemented:" in out
    assert rec.is_file()
    assert main(["--replay", str(rec)]) == 0
    assert "replay ok" in capsys.readouterr().out
