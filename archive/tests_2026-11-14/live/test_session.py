"""``bloonsim.live.session``: the guarded input backend, the stop switch and the session log of the practice
navigation (moved from the archived Battles TV recorder's ``btv/session.py``; these two tests came from its
``tests/btv/test_session.py``, now under ``archive/btv_recorder/tests/btv/``). No game, no click."""

from __future__ import annotations

import json

import pytest

from bloonsim.live import session as S
from bloonsim.screen.actuator import DryRunBackend


def test_guarded_backend(tmp_path):
    stop = S.StopSwitch(tmp_path / "STOP")
    inner = DryRunBackend()
    with pytest.raises(S.ClickRefused):
        S.GuardedBackend(inner, stop, phase="phase0").click(1, 1)
    with pytest.raises(S.ClickRefused):
        S.GuardedBackend(inner, stop, phase="phase0").key("a")
    slept: list[float] = []
    t = [100.0]
    g = S.GuardedBackend(inner, stop, phase="armed", deny_rects=[(10, 10, 20, 20)], min_gap_s=1.0, jitter_s=0.0,
                         max_clicks=2, sleep=lambda s: (slept.append(s), t.__setitem__(0, t[0] + s)),
                         clock=lambda: t[0])
    with pytest.raises(S.ClickRefused, match="denylisted"):
        g.click(15, 15)
    g.click(50, 50)
    g.click(60, 60)
    assert slept == [1.0] and inner.log == ["click left 50.0 50.0", "click left 60.0 60.0"]
    with pytest.raises(S.Disarmed):
        g.click(70, 70)
    with pytest.raises(S.Disarmed):
        g.move(1, 1)
    g2 = S.GuardedBackend(DryRunBackend(), stop, phase="armed", min_gap_s=0, jitter_s=0)
    with pytest.raises(S.ClickRefused):
        g2.key("cmd")
    (tmp_path / "STOP").touch()
    with pytest.raises(S.StopRequested):
        g2.click(1, 1)
    assert g2.inner.log == []


def test_guarded_backend_turns_input_errors_into_session_stops(tmp_path):
    from bloonsim.btv import inproc as I

    class Failing(DryRunBackend):
        def __init__(self, exc):
            super().__init__()
            self.exc = exc

        def click(self, x, y, button="left"):
            raise self.exc

    log = S.SessionLog(tmp_path / "s.jsonl")
    stop = S.StopSwitch(tmp_path / "STOP")
    g = S.GuardedBackend(Failing(I.InputRefused(3, I.NO_WINDOW)), stop, phase="armed", min_gap_s=0, jitter_s=0,
                         log=log)
    with pytest.raises(S.HumanNeeded, match="no window"):
        g.click(1, 1)
    g = S.GuardedBackend(Failing(I.InputRefused(4, I.DORMANT)), stop, phase="armed", min_gap_s=0, jitter_s=0,
                         log=log)
    with pytest.raises(S.Disarmed, match="dormant"):
        g.click(1, 1)
    with pytest.raises(S.Disarmed):  # disarmed for good
        g.move(1, 1)
    assert [r["kind"] for r in log.rows] == ["input_refused", "input_refused"]
    assert [r["result"] for r in log.rows] == [I.NO_WINDOW, I.DORMANT]
    g = S.GuardedBackend(Failing(RuntimeError("something else")), stop, phase="armed", min_gap_s=0, jitter_s=0)
    with pytest.raises(RuntimeError, match="something else"):
        g.click(1, 1)


def test_session_log_rows_and_stop_switch(tmp_path):
    log = S.SessionLog(tmp_path / "d" / "nav.jsonl")
    r = log.row("click", x=1, el="shadowed")
    log.close()
    assert r["kind"] == "click" and r["el_"] == "shadowed" and log.kinds("click") == [r]
    assert json.loads((tmp_path / "d" / "nav.jsonl").read_text(encoding="utf-8").splitlines()[0])["x"] == 1
    stop = S.StopSwitch(tmp_path / "STOP")
    stop.check()
    stop.interrupted = True
    with pytest.raises(S.StopRequested, match="interrupted"):
        stop.check()


def test_the_harvester_log_is_the_live_one():
    from bloonsim.btv import session as BS

    assert BS.SessionLog is S.SessionLog
