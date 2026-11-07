"""The importer on recorder v6 (G3 ``live-hooks``): the round-ended flag and the net-tick records.

* A synthetic v6 export (a fresh park match from tick 0, both fields with towers, ``sim_export`` writing
  ``round_end`` from ``completed_at``, setup records): the same frames without the flag fall back to the
  approximation. (Its gate run, 0 builder / 0 documented on ``round_phase``, is archived with ``live.gate``.)
* Planted ``nettick`` records (``trace.writer``) make ``memobs.ages(...).opponent_cash_age_ticks`` the frames since
  the arrival (exact, ``source`` 0), whatever the frame they are attached to; ``Importer.mirror_latency_s`` is the
  planted ping, else the planted sender-clock lag; the feed hands it to the decision layer.
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from bloonsim.trace import format as F

pytestmark = pytest.mark.needs_game_data

RULES = ["Default/Default", "Difficulty/Medium", "Modes/Assault", "Modes/FreePowerups", "Modes/BoostsOnly"]
TOWERS = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
#: a fresh park match: round 1 starts at engine tick 360, completes at 1341 (both fields), round 2 starts at 1582
#: and completes at 2447: two round ends and one round start
EXPORT_TICKS = 2600


# ------------------------------------------------------------------------------------------------------------------
# a synthetic match, exported as the recorder writes it (v6), with the setup records live.gate needs
# ------------------------------------------------------------------------------------------------------------------
def _match(gd):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    lo = Loadout(TOWERS)
    # the configuration trace.dataset.open_context rebuilds from the setup records (seed 0, default mode / ruleset)
    cfg = MatchConfig(map_name="park", loadouts=(lo, lo), seed=0, mode="Assault", ruleset="FreePowerups_BoostsOnly")
    return Match.new(cfg, gd)


def _actions(m):
    from bloonsim.maps_ai.book import load_book, side_spots
    from bloonsim.match.actions import PlaceTower, SendBloons

    t = m.state.tick
    if t == 5:
        book = load_book()
        for pl, side in ((0, "left"), (1, "right")):
            m.submit(pl, [PlaceTower(tw, *side_spots(book, "park", side)[tw][0])
                          for tw in ("Bloonchipper", "MonkeyApprentice")], at_tick=t)
    if t in (700, 1000):  # the opponent spends: its mirror cash drops between two net ticks
        m.submit(1, [SendBloons("RedGroup1")], at_tick=t)


def _run(gd, ticks):
    """Step the match; per tick the frame tick and both slots' records (sim_export), plus each slot's clock."""
    from bloonsim.trace.sim_export import SimExporter, install_dead_task_recorder

    m = _match(gd)
    ex = SimExporter(gd, dead=install_dead_task_recorder(m))
    header = ex.header_records(m.state)
    rows, completed = [], {}
    for _ in range(ticks):
        _actions(m)
        m.step()
        f = m.state.tick - 1  # the recorder's frame tick
        rows.append((f, {s: ex.frame_records(m.state, s) for s in (0, 1)},
                     {s: float(m.state.players[s].game_time) for s in (0, 1)}))
        completed[f] = [sd.round.completed_at for sd in m.state.sides]
    return m, header, rows, completed


def _write(path: Path, header, rows, planted=None) -> Path:
    """``planted[(frame tick, slot)]``: records written right before that slot's frame of that tick."""
    from bloonsim.trace.writer import TraceWriter

    planted = planted or {}
    with TraceWriter(path, header_extra={"match": {"index": 0, "local_slot": 0, "spectating": False,
                                                   "live_online": False, "source": "bloonsim"}}) as w:
        w.records(header)
        for s in (0, 1):
            w.record(F.R_SETUP, {"slot": s, "side": s, "game_mode": F.GAME_MODES.index("Assault"), "game_type": 1,
                                 "difficulty": 1, "map": "park", "rules": RULES, "towers": list(TOWERS),
                                 "powers": []})
        for f, recs, _clock in rows:
            for s in (0, 1):
                w.records(planted.get((f, s), []))
                w.records(recs[s])
    return path


@pytest.fixture(scope="module")
def run(gd):
    return _run(gd, EXPORT_TICKS)


@pytest.fixture(scope="module")
def export(run, tmp_path_factory):
    _m, header, rows, _completed = run
    return _write(tmp_path_factory.mktemp("hooks") / "v6_export.btrace", header, rows)


def _importer(gd, local_slot=0):
    from bloonsim.live.importer import Importer, LiveContext
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.trace.sim_export import SimExporter
    from bloonsim.trace.view import Names

    ex = SimExporter(gd)
    lo = Loadout(TOWERS)
    cfg = MatchConfig(map_name="park", loadouts=(lo, lo), seed=0, mode="Assault", ruleset="FreePowerups_BoostsOnly")
    return Importer(LiveContext(gd=gd, config=cfg, names=Names(ex.tower_names, ex.power_names, 0, 1),
                                local_slot=local_slot, offset=0, rects=None, path_index_is_route=True))


def _snapshots(path: Path, strip=None):
    """The trace's per-tick snapshots; ``strip``: frame keys removed / ``"netticks"`` emptied (a v5-like stream)."""
    from bloonsim.live.importer import snapshots_of
    from bloonsim.trace.reader import Trace

    def frames():
        for fr in Trace.open(path).frames():
            for k in strip or ():
                if k == "netticks":
                    fr.netticks = []
                else:
                    fr.frame.pop(k, None)
            yield fr

    return snapshots_of(frames())


# ------------------------------------------------------------------------------------------------------------------
# round_end: round_phase / completed_at exact
# ------------------------------------------------------------------------------------------------------------------
# the v6 export gated by live.gate (round_phase exact) is archived with the gate: archive/orphans/tests/live/test_hooks.py


def test_without_the_flag_the_approximation_is_used(gd, run, export):
    """The same frames without ``round_end`` (a v1-v5 frame): the approximation path (the sim export writes no
    ``round.spawning``, so it diverges from the engine), i.e. the flag is what makes the v6 import exact."""
    _m, _h, _rows, completed = run
    imp = _importer(gd)
    differ = 0
    for snap in _snapshots(export, strip=("round_end",)):
        imp.update(snap)
        got = [sd.round.completed_at is not None for sd in imp.ms.sides]
        differ += got != [c is not None for c in completed[snap.tick]]
    assert differ > 100


# ------------------------------------------------------------------------------------------------------------------
# nettick: the opponent cash age exact, the mirror latency
# ------------------------------------------------------------------------------------------------------------------
PING = 0.085  # s: float(85 ms) / 1000 as the recorder writes it (f32)
CLOCK_LAG = 0.150  # s: our clock at arrival - the sender's clock at send (records without a ping)


def _nettick(slot, mirror_tick, local_tick, cash, **kw):
    return (F.R_NETTICK, {"slot": slot, "source": F.NETTICK_HOOK, "local_tick": local_tick,
                          "mirror_tick": mirror_tick, "wall_ns": 10**12 + mirror_tick, "cash": cash, "income": 260.0,
                          "process_mul": 1.0, **kw})


def _planted(rows):
    """Net ticks every 120 frames from frame 400 on (an offset of 7 against the sim's own 2 s net tick):

    * mirror slot 1 (our slot 0): the message before slot 0's frame ``m`` (``local_tick`` m) or, every other one,
      between slot 0's and slot 1's frame ``m`` (``local_tick`` m + 1); ``ping`` set;
    * mirror slot 0 (our slot 1): between slot 0's frame ``m - 1`` and slot 1's frame ``m - 1`` (``mirror_tick`` m:
      attached to a frame of the tick before the one that shows it); no ping, the sender clock ``opp_game_time``.
    """
    clock = {f: c for f, _r, c in rows}
    planted: dict[tuple[int, int], list] = {}
    arrivals = []
    for k, m in enumerate(range(407, rows[-1][0] - 2, 120)):
        arrivals.append(m)
        if k % 2 == 0:
            planted.setdefault((m, 0), []).append(_nettick(1, m, m, 1000.0 + m, ping=PING))
        else:
            planted.setdefault((m, 1), []).append(_nettick(1, m, m + 1, 1000.0 + m, ping=PING))
        # our (slot 1) clock at arrival = the end of slot 1's frame m - 2; ping 0 = not measured
        planted.setdefault((m - 1, 1), []).append(
            _nettick(0, m, m - 1, 2000.0 + m, ping=0.0, opp_game_time=clock[m - 2][1] - CLOCK_LAG))
    return planted, arrivals


@pytest.fixture(scope="module")
def nettick_trace(run, tmp_path_factory):
    _m, header, rows, _c = run
    rows = rows[:1600]
    planted, arrivals = _planted(rows)
    return _write(tmp_path_factory.mktemp("hooks_net") / "v6_netticks.btrace", header, rows, planted), arrivals


def test_planted_netticks_make_the_cash_age_exact(gd, nettick_trace):
    """Both mirrors: from the first record on, ``ages(...)`` gives the frames since the last arrival exactly
    (``opponent_cash_exact``, ``net_source`` 0), including a record attached one frame before the frame that shows
    it (it waits for that frame) and across the opponent's spending between two net ticks (the detection would reset
    the age there); without the records the importer's own detection gives different ages."""
    from bloonsim.live.memobs import ages

    path, arrivals = nettick_trace
    imps = {0: _importer(gd, 0), 1: _importer(gd, 1)}
    plain = _importer(gd, 0)
    checked = {0: 0, 1: 0}
    differs = 0
    plain_snaps = iter(_snapshots(path, strip=("netticks",)))
    for snap in _snapshots(path):
        ps = next(plain_snaps)
        assert ps.tick == snap.tick
        plain.update(ps)
        for me, imp in imps.items():
            imp.update(snap)
            a = ages(imp, me)
            last = max((m for m in arrivals if m <= snap.tick), default=None)
            if last is None:
                assert not a.opponent_cash_exact and a.net_source is None
                continue
            assert a.opponent_cash_age_ticks == a.opponent_income_age_ticks == snap.tick - last, (me, snap.tick)
            assert a.opponent_cash_exact and a.net_source == F.NETTICK_HOOK
            checked[me] += 1
        if snap.tick >= arrivals[0]:
            differs += ages(plain, 0).opponent_cash_age_ticks != ages(imps[0], 0).opponent_cash_age_ticks
            assert not ages(plain, 0).opponent_cash_exact and ages(plain, 0).net_source is None
    assert checked[0] == checked[1] > 1000
    assert imps[0].net_records == [0, len(arrivals)] and imps[1].net_records == [len(arrivals), 0]
    assert imps[0].net_last[1]["cash"] == 1000.0 + arrivals[-1]
    assert differs > 100


def test_mirror_latency_from_ping_then_sender_clock(gd, nettick_trace):
    """``mirror_latency_s``: None before any record; the planted ping (median of the last 8) on our slot 0; on our
    slot 1, whose records carry no ping (0 = not measured), our clock at arrival minus the sender's clock."""
    path, arrivals = nettick_trace
    imps = {0: _importer(gd, 0), 1: _importer(gd, 1)}
    for snap in _snapshots(path):
        for imp in imps.values():
            if snap.tick < arrivals[0] - 1:
                assert imp.mirror_latency_s() is None
            imp.update(snap)
    assert imps[0].mirror_latency_s() == pytest.approx(PING, abs=1e-7)
    assert imps[1].mirror_latency_s() == pytest.approx(CLOCK_LAG, abs=1e-9)
    assert len(imps[1]._lat_clock) == 8 and not imps[1]._lat_ping


def test_feed_hands_the_mirror_latency_to_the_decision_layer(gd, nettick_trace):
    from bloonsim.live.feed import ReplayFeed

    path, _arrivals = nettick_trace
    imp = _importer(gd, 0)
    feed = ReplayFeed(iter(()), imp, 0, mirror_latency_s=0.3)
    assert feed.decision_kwargs()["latency_s"] == 0.3  # no record yet: the value given to the feed
    for snap in _snapshots(path):
        imp.update(snap)
    assert feed.decision_kwargs()["latency_s"] == pytest.approx(PING, abs=1e-7)


def test_ages_default_without_records():
    """``ObservationAges`` keeps its two positional fields (older callers) and defaults to "not exact"."""
    from bloonsim.live.memobs import ObservationAges

    a = ObservationAges(12, 12)
    assert a.opponent_cash_exact is False and a.net_source is None


# the recorded v5 Training trace gated by live.gate is archived with the gate: archive/orphans/tests/live/test_hooks.py


def test_recorder_gaps_closed_by_v6():
    from bloonsim.live.memstate import CLOSED_V6, FIELD_TABLE, MEMORY, RECORDER_GAPS

    st = {g.name: g.status for g in RECORDER_GAPS}
    for name in ("low-latency live channel", "wall-clock stamp per frame", "net-tick arrival", "round-ended flag"):
        assert st[name] == CLOSED_V6 == "closed by recorder v6, static checks; live test: G3 session E8"
    assert st["live online recording"].startswith("closed 2026-11-01 (branch live-armed")
    assert all(s == "open" for n, s in st.items() if n not in (
        "low-latency live channel", "wall-clock stamp per frame", "net-tick arrival", "round-ended flag",
        "live online recording"))
    row = next(f for f in FIELD_TABLE if f.target == "sides[s].round.completed_at")
    assert row.source == MEMORY and "round_end" in row.record
    assert any("nettick" in f.record for f in FIELD_TABLE)


def test_nan_ping_and_clock_are_ignored(gd):
    """A record without ping / sender clock (NaN: the writer's defaults) sets the age but no latency sample."""
    from bloonsim.live.memstate import LiveSnapshot
    from bloonsim.trace.reader import Frame

    imp = _importer(gd, 0)

    def fr(slot, tick, nts=()):
        return Frame(slot=slot, tick=tick, frame={"slot": slot, "tick": tick, "clock": tick / 60.0},
                     netticks=list(nts), complete=True)

    rec = {"slot": 1, "source": F.NETTICK_HOOK, "local_tick": 3, "mirror_tick": 3, "ping": math.nan,
           "opp_game_time": math.nan}
    for t in range(6):
        imp.update(LiveSnapshot(tick=t, frames={0: fr(0, t, [rec] if t == 3 else ()), 1: fr(1, t)}, seq=t))
    assert imp.net_age(1) == 2 and imp.net_exact(1) and imp.mirror_latency_s() is None
