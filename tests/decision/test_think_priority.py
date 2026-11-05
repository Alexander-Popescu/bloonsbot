"""Think queue priorities (E10 match 10b r23: the field survival scan waited 1,491 ms behind a threat think and was
late-stopped with 0 forks): scan first, kill scan second, threat / event third, speculation last; a running lower
think yields to a waiting scan; a scan think is never late-stopped (``bloonsim.live.thinker.ThreadRunner``)."""

from __future__ import annotations

import threading
import time

from bloonsim.decision.speculate import SPEC_PRIORITY
from bloonsim.decision.thinks import PRIORITY, ThinkTicket, ticket
from bloonsim.live.thinker import ThreadRunner


def _wait(cond, timeout=5.0):
    t0 = time.perf_counter()
    while not cond():
        if time.perf_counter() - t0 > timeout:
            raise AssertionError("timed out")
        time.sleep(0.002)


def test_priority_order():
    from bloonsim.decision.thinks import EVENT_KILL_PRIORITY

    # [e10_match12] the periodic kill scan is level with the survive / threat thinks (submit order): at priority 1 it
    # starved every survive check; a rush EVENT's kill / counter ticket is above them
    assert PRIORITY["scan"] < EVENT_KILL_PRIORITY < PRIORITY["kill"] == PRIORITY["counter"] == PRIORITY["threat"]
    assert PRIORITY["threat"] == PRIORITY["event"] == PRIORITY["survive"] < PRIORITY["loop"] < SPEC_PRIORITY
    assert ticket("kill", 10, 20, event=True).priority == EVENT_KILL_PRIORITY
    assert ticket("counter", 10, 20, event=True).priority == EVENT_KILL_PRIORITY
    assert ticket("kill", 10, 20).priority == PRIORITY["kill"]


def test_priority_over_fifo():
    r = ThreadRunner()
    gate, order = threading.Event(), []
    try:
        r.submit(ticket("loop", 0, 0), lambda stop: gate.wait(5.0))  # holds the thread, ignores its stop
        _wait(lambda: r.ran == 1)
        spec = ThinkTicket(query_id="spec@0#1", kind="spec", launch_tick=0, ready_tick=0, priority=SPEC_PRIORITY)
        # a rush event's kill (EVENT_KILL_PRIORITY) goes before the threat; the periodic kill scan would be FIFO with it
        for tk in (spec, ticket("threat", 0, 0), ticket("kill", 0, 0, event=True), ticket("scan", 0, 0)):
            r.submit(tk, lambda stop, k=tk.kind: order.append(k))
        gate.set()
        _wait(lambda: len(order) == 4)
        assert order == ["scan", "kill", "threat", "spec"]
    finally:
        r.close()


def test_scan_behind_threat_starts_within_one_step():
    r = ThreadRunner()
    steps, started = [], {}

    def threat(stop):
        while len(steps) < 500:
            if stop():
                return ("partial", len(steps))
            steps.append(1)
            time.sleep(0.01)  # one fork
        return ("full", len(steps))

    def scan(stop):
        started["n"] = len(steps)
        return "scan done"

    try:
        r.submit(ticket("threat", 0, 0), threat)
        _wait(lambda: len(steps) >= 3)
        r.submit(ticket("scan", 1, 1), scan)
        _wait(lambda: "n" in started)
        got = {t.kind: (o, tm) for t, o, tm in r.ready(10)}
        out, tm = got["threat"]
        assert out[0] == "partial" and tm.yielded_for == "scan" and tm.stopped
        assert started["n"] == out[1]  # no fork of the threat after the scan arrived but the one in flight
        assert got["scan"][0] == "scan done" and got["scan"][1].wait_ms < 500.0
        assert r.yielded == 1
    finally:
        r.close()


def test_kill_yields_to_scan_not_to_threat():
    r = ThreadRunner()
    gate = threading.Event()
    seen = {}

    def kill(stop):
        gate.wait(5.0)
        seen["stop"] = stop()
        return "kill"

    try:
        r.submit(ticket("kill", 0, 0), kill)
        _wait(lambda: r.ran == 1)
        r.submit(ticket("threat", 0, 0), lambda stop: "threat")  # lower priority: no yield
        gate.set()
        _wait(lambda: "stop" in seen)
        assert seen["stop"] is False
    finally:
        r.close()


def test_kill_holding_an_affordable_kill_does_not_yield_to_scan():
    """[kill.no_yield] e10_match15 r29: kill@40377 '[yielded for scan]', late 642 ticks; a hold ticket keeps running."""
    r = ThreadRunner()
    gate = threading.Event()
    seen = {}

    def kill(stop):
        gate.wait(5.0)
        seen["stop"] = stop()
        return "kill"

    try:
        r.submit(ticket("kill", 0, 0, hold=True), kill)
        _wait(lambda: r.ran == 1)
        r.submit(ticket("scan", 0, 0), lambda stop: "scan")
        gate.set()
        _wait(lambda: "stop" in seen)
        assert seen["stop"] is False and r.yielded == 0
    finally:
        r.close()


def test_failing_scan_is_not_late_stopped():
    # every late-stop limit is in the past: the threat think stops, the scan think never does
    r = ThreadRunner(clock=lambda: 100.0, tick_time=lambda t: 0.0)
    try:
        r.submit(ticket("scan", 0, 0), lambda stop: [stop() for _ in range(3)])
        r.submit(ticket("threat", 0, 0), lambda stop: [stop() for _ in range(3)])
        _wait(lambda: not r.busy())
        got = {t.kind: (o, tm) for t, o, tm in r.ready(10)}
        assert got["scan"][0] == [False, False, False] and not got["scan"][1].stopped
        assert got["threat"][0] == [True, True, True] and got["threat"][1].yielded_for is None
    finally:
        r.close()


def test_lockstep_never_yields():
    r = ThreadRunner(lockstep=True)
    steps = []

    def threat(stop):
        for _ in range(20):
            if stop():
                return "partial"
            steps.append(1)
            time.sleep(0.005)
        return "full"

    try:
        r.submit(ticket("threat", 0, 0), threat)
        _wait(lambda: len(steps) >= 2)
        r.submit(ticket("scan", 0, 0), lambda stop: "scan")
        got = {t.kind: o for t, o, _tm in r.ready(10)}
        assert got == {"threat": "full", "scan": "scan"}
    finally:
        r.close()
