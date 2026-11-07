"""Memory feed (``bloonsim.live``): the Observation imported from a snapshot equals the engine's.

* Synthetic snapshots: a headless match exported every tick with the recorder's encoder (``trace.sim_export``) and
  imported; the imported Observation equals ``build_observation`` on the engine state field by field (documented
  fields aside), ``own_field_sends`` and the synthesised events exactly.
* Hand-built queue frames: the SEND_STARTED rules (arrival into an empty queue, promotion, a wave seen behind).
* The fork base steps like a match.
* The feeds: the growing-file reader decodes a trace written in pieces exactly like the whole file; the replay feed
  steps, stamps and logs.
"""

from __future__ import annotations

import math

import pytest

from bloonsim.match.config import Loadout, MatchConfig, Visibility, VisibilityConfig

pytestmark = pytest.mark.needs_game_data

META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")


def test_memory_preset():
    v = VisibilityConfig.memory()
    assert v.opponent_cash is Visibility.NET_SYNCED and v.opponent_income is Visibility.NET_SYNCED
    for name in ("opponent_lives", "opponent_towers", "opponent_tower_targeting", "opponent_bloons",
                 "opponent_send_queue", "opponent_power_activations", "opponent_power_state", "opponent_loadout",
                 "bloon_health"):
        assert getattr(v, name) is Visibility.EXACT, name


# ------------------------------------------------------------------------------------------------------------------
# synthetic snapshots from a headless match
# ------------------------------------------------------------------------------------------------------------------
def _spot(side, tower, k=0):
    from bloonsim.maps_ai.book import load_book, side_spots

    return side_spots(load_book(), "park", side)[tower][k]


def _match(gd):
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    def board(side):
        x, y = _spot(side, "Bloonchipper")
        wx, wy = _spot(side, "MonkeyApprentice")
        return (TowerSpec("Bloonchipper", x, y, (0, 0)), TowerSpec("MonkeyApprentice", wx, wy, (1,)))

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(META), Loadout(META)), seed=1, core="py")
    sc = Scenario(config=cfg, round=8, time_into_round=0.0,
                  players=(PlayerSpec(cash=1e5, income=300.0, lives=150, towers=board("left")),
                           PlayerSpec(cash=1e5, income=300.0, lives=150, towers=board("right"))))
    return Match.from_state(build_state(sc, gd), gd)


def _sim_importer(gd, match):
    from bloonsim.live.importer import Importer, LiveContext
    from bloonsim.trace.sim_export import SimExporter
    from bloonsim.trace.view import Names

    ex = SimExporter(gd)
    ctx = LiveContext(gd=gd, config=match.state.config, names=Names(ex.tower_names, ex.power_names, 0, 1),
                      local_slot=0, offset=0, rects=None, path_index_is_route=True)
    return ex, Importer(ctx)


def _export(match, path, ticks, chunk_bytes=16384):
    """``trace.sim_export.export_match`` with small zlib chunks (the recorder flushes about once per second)."""
    from bloonsim.trace.sim_export import SimExporter, install_dead_task_recorder
    from bloonsim.trace.writer import TraceWriter

    ex = SimExporter(match.gd, dead=install_dead_task_recorder(match))
    with TraceWriter(path, header_extra={"match": {"index": 0, "local_slot": 0, "spectating": False,
                                                   "source": "bloonsim"}}, chunk_bytes=chunk_bytes) as w:
        w.records(ex.header_records(match.state))
        for _ in range(ticks):
            match.step()
            for slot in (0, 1):
                w.records(ex.frame_records(match.state, slot))
    return path


# the field-by-field comparison with the engine's Observation (live.gate.compare_observations) is archived with the
# gate: archive/orphans/tests/live/test_memobs_trace.py


# ------------------------------------------------------------------------------------------------------------------
# SEND_STARTED synthesis from hand-built queue frames
# ------------------------------------------------------------------------------------------------------------------
def _wave(index, wid, bloon_flag, count, interval, timer):
    return {"queue": 0, "camo": 0, "regen": 0, "sent": 1, "index": index, "bloon_type": bloon_flag, "count": count,
            "raw_interval": interval, "duration": interval * count, "id": wid, "interval": interval, "timer": timer,
            "n_mods": 0, "ptr": 1000 + wid}


def _frame(slot, tick, waves):
    from bloonsim.trace.reader import Frame

    return Frame(slot=slot, tick=tick, frame={"slot": slot, "tick": tick, "clock": math.nan}, waves=list(waves),
                 complete=True)


def test_send_started_rules(gd):
    """Arrival into an empty queue: SEND_STARTED at the arrival step with starts_tick = it; a wave behind the head is
    promoted when the head leaves: starts_tick = the tick after the head's last spawn, event one tick earlier; a
    single-bloon set that starts and leaves between two observations is still listed once (own_field_sends)."""
    from bloonsim.constants import BLOON_TYPE_FLAGS, DT
    from bloonsim.f32 import f32
    from bloonsim.live.importer import Importer, LiveContext
    from bloonsim.live.memstate import LiveSnapshot
    from bloonsim.match.observation import build_observation, sent_step
    from bloonsim.trace.view import Names

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(META), Loadout(META)), seed=1)
    imp = Importer(LiveContext(gd=gd, config=cfg, names=Names([], [], 0, 1), local_slot=0, offset=0))
    red = gd.send("RedGroup1")
    q = int(red.quantity)
    step = sent_step(q, float(red.interval))
    # the recurrence of a fresh wave (the game starts the timer at -Interval)
    def states(n):
        t, rem, out = f32(-float(red.interval)), q, []
        for _ in range(n):
            t = f32(t + DT)
            if t >= step:
                t = f32(t - step)
                rem -= 1
            out.append((rem, t))
        return out

    flag = BLOON_TYPE_FLAGS[red.bloon]
    run = states(400)
    last = next(i for i, (rem, _t) in enumerate(run) if rem == 0)  # the head's last spawn: index `last`
    arrive = 100  # frame tick of the arrival (ticked once in that step: engine tick 101, step 100)
    frames = []
    for t in range(95, arrive + last + 40):
        waves = []
        k = t - arrive
        if 0 <= k <= last - 1:
            rem, tm = run[k]
            waves.append(_wave(0, 7, flag, rem, step, tm))
            if k >= 5:  # a second wave queued behind from k = 5
                waves.append(_wave(1, 8, flag, q, step, f32(-float(red.interval))))
        elif k >= last and k - last < len(run):
            j = k - last - 1  # promoted: not ticked in the frame where the head left
            rem, tm = (q, f32(-float(red.interval))) if j < 0 else run[j]
            if rem > 0:
                waves.append(_wave(0, 8, flag, rem, step, tm))
        frames.append((t, waves))
    for i, (t, waves) in enumerate(frames):
        imp.update(LiveSnapshot(tick=t, frames={0: _frame(0, t, waves), 1: _frame(1, t, [])}, seq=i))
    st = [(e.tick, e.data["starts_tick"], e.data["bloonset"]) for e in imp.ms.events.events
          if e.kind.value == "send_started"]
    assert st[0] == (arrive, arrive, "RedGroup1")  # engine tick = frame tick + 1 (offset 0), event = its step
    head_left = arrive + last  # frame in which wave 7 is gone (its last spawn in that step)
    assert st[1] == (head_left, head_left + 1, "RedGroup1")
    obs = build_observation(imp.ms, gd, 0, VisibilityConfig.memory(), 0)
    firsts = [e[0] for e in obs.own_field_sends if e[5]]
    assert len(firsts) == 2 and firsts[0] < firsts[1]


# the equality gate on recorded traces (live.gate.run_gate) is archived: archive/orphans/tests/live/test_memobs_trace.py


def test_fork_steps_like_a_match(gd):
    """The fork base is a normal engine state: a Match runs from it."""
    from bloonsim.live.memstate import LiveSnapshot
    from bloonsim.match.match import Match
    from bloonsim.trace.sim_export import sim_frames

    m = _match(gd)
    ex, imp = _sim_importer(gd, m)
    r0 = m.state.round.current
    k = 0
    while k < 6000 and not any(r > r0 for r in imp.round_start_tick):  # until a round start is seen
        m.step()
        imp.update(LiveSnapshot(tick=m.state.tick - 1, frames={f.slot: f for f in sim_frames(ex, m.state)}, seq=k))
        k += 1
    assert any(r > r0 for r in imp.round_start_tick)
    for _ in range(90):
        m.step()
        imp.update(LiveSnapshot(tick=m.state.tick - 1, frames={f.slot: f for f in sim_frames(ex, m.state)}, seq=k))
        k += 1
    base = imp.fork()
    # the round's natural waves, rebuilt from the round file at the round's age, equal the engine's
    for s in (0, 1):
        got = [(w.bloon, w.remaining_count, w.timer) for w in base.sides[s].spawner.natural_waves]
        want = [(w.bloon, w.remaining_count, w.timer) for w in m.state.sides[s].spawner.natural_waves]
        assert got == want and got
    fork = Match.from_state(base, gd)
    t = fork.tick
    fork.step(60)
    assert fork.tick == t + 60


# ------------------------------------------------------------------------------------------------------------------
# feeds
# ------------------------------------------------------------------------------------------------------------------
def test_growing_reader_matches_the_whole_file(gd, tmp_path):
    from bloonsim.live.feed import GrowingTraceReader
    from bloonsim.trace.reader import Trace

    m = _match(gd)
    src = _export(m, tmp_path / "src.btrace", 240)
    data = src.read_bytes()
    dst = tmp_path / "live.btrace"
    rd = GrowingTraceReader(dst)
    got = []
    for cut in (5, 40, len(data) // 3, len(data) // 3 + 7, 2 * len(data) // 3, len(data)):
        dst.write_bytes(data[:cut])  # the recorder appending: a partial chunk is left for the next poll
        got += rd.poll()
    whole = list(Trace.open(src).frames())
    assert sum(len(s.frames) for s in got) == len(whole)
    assert [s.tick for s in got] == sorted({f.tick for f in whole})
    assert all(s.complete for s in got)


def test_memory_feed_over_the_growing_file(gd, tmp_path):
    """MemoryFeed imports every new snapshot in order and observes the newest; a step with nothing new times out."""
    from bloonsim.live.feed import GrowingTraceReader, MemoryFeed
    from bloonsim.screen.live import FreshnessLog

    m = _match(gd)
    src = _export(_match(gd), tmp_path / "src.btrace", 180)
    data = src.read_bytes()
    dst = tmp_path / "live.btrace"
    dst.write_bytes(data[: len(data) // 2])
    _ex, imp = _sim_importer(gd, m)
    feed = MemoryFeed(GrowingTraceReader(dst), imp, 0, freshness=FreshnessLog(every=0))
    s1 = feed.step(timeout=1.0)
    dst.write_bytes(data)
    s2 = feed.step(timeout=1.0)
    assert s2.observation.tick > s1.observation.tick
    assert feed.snapshots == 180 and imp.n == 180
    assert s2.estimate.snapshot.tick == s2.observation.tick - 1
    with pytest.raises(TimeoutError):
        feed.step(timeout=0.05)


def test_replay_feed_steps_and_logs(gd, tmp_path):
    from bloonsim.live.feed import ReplayFeed
    from bloonsim.live.importer import snapshots_of
    from bloonsim.screen.live import FreshnessLog
    from bloonsim.trace.reader import Trace

    m = _match(gd)
    src = _export(_match(gd), tmp_path / "src.btrace", 300)
    ex, imp = _sim_importer(gd, m)
    imp.ctx.offset = 0  # an export's frame tick is state.tick - 1, like the recorder's
    feed = ReplayFeed(snapshots_of(Trace.open(src).frames()), imp, 0, speed=20.0, freshness=FreshnessLog(every=0))
    steps = []
    while not feed.done and len(steps) < 40:
        try:
            steps.append(feed.step(timeout=2.0))
        except TimeoutError:
            break
    assert len(steps) >= 5
    s = steps[-1]
    assert s.observation.player == 0 and s.t_built >= s.t_perceived >= s.t_dequeued
    assert feed.freshness.n == len(steps)
    assert set(feed.slot_kwargs()) == {"reaction_delay_ticks"}
    assert feed.decision_kwargs()["react_stamp_ticks"] == 11  # E2: 171 ms
    ticks = [st.observation.tick for st in steps]
    assert ticks == sorted(ticks) and len(set(ticks)) == len(ticks)
