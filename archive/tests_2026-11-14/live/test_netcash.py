"""The opponent's synced cash / income on the live feed carry the engine's NET_SYNCED meaning (branch ``live-netcash``).

``VisibilityConfig.memory()`` makes the opponent's cash and income ``NET_SYNCED``: the Observation holds the raw value
of the last net tick (``PlayerState.synced_opponent_cash / income``) and the belief (``OpponentBelief.measured_cash``)
adds the payouts since. The mirror's current cash already holds those payouts (its income timer pays between net
ticks), so the importer hands the last net tick's raw values instead (``Importer.net_synced``): the v6 ``nettick``
record's, else the mirror's values in the frame of the detected net tick.

* A headless match exported with ``sim_export`` (both slots), with ``nettick`` records planted on the engine's own
  net-tick deliveries: at every decision tick the live Observation's ``opponent.cash`` / ``.income`` equal the harness
  Observation's (``build_observation`` with ``VisibilityConfig.memory()``), both observers, and ``OpponentBelief`` fed
  from the live feed gives the harness belief's cash / income intervals (with and without a view latency); the gate
  compares the two fields there (0 builder, 0 sim, not documented for the observer whose opponent is a mirror).
* v1-v5 (no records): the synced value is the mirror's in the frame of the detected net tick, not its later payouts.
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from bloonsim.trace import format as F

pytestmark = pytest.mark.needs_game_data

TOWERS = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
RULES = ["Default/Default", "Difficulty/Medium", "Modes/Assault", "Modes/FreePowerups", "Modes/BoostsOnly"]
TICKS = 1900
EVERY = 6


def _config():
    from bloonsim.match.config import Loadout, MatchConfig

    lo = Loadout(TOWERS)
    # the configuration trace.dataset.open_context rebuilds from the setup records (tests/live/test_hooks.py)
    return MatchConfig(map_name="park", loadouts=(lo, lo), seed=0, mode="Assault", ruleset="FreePowerups_BoostsOnly")


def _actions(m):
    """Both players place towers, then spend between net ticks (sends): the mirror's cash moves off the last synced
    value both by its payouts and by the spending."""
    from bloonsim.maps_ai.book import load_book, side_spots
    from bloonsim.match.actions import PlaceTower, SendBloons

    t = m.state.tick
    if t == 5:
        book = load_book()
        for pl, side in ((0, "left"), (1, "right")):
            m.submit(pl, [PlaceTower("MonkeyApprentice", *side_spots(book, "park", side)["MonkeyApprentice"][0])],
                     at_tick=t)
    for p, start, every in ((1, 400, 67), (0, 430, 73)):  # sends off the 2 s net-tick phase, both players
        if t >= start and (t - start) % every == 0:
            m.submit(p, [SendBloons("RedGroup1")], at_tick=t)


def _nettick(mirror, tick, payload):
    return (F.R_NETTICK, {"slot": mirror, "source": F.NETTICK_HOOK, "local_tick": tick, "mirror_tick": tick,
                          "wall_ns": 0, "cash": float(payload["cash"]), "income": float(payload["income"]),
                          "process_mul": 1.0, "ping": 0.0})


@pytest.fixture(scope="module")
def run(gd):
    return _run(gd)


def _run(gd):
    """Step the headless match. Per tick: both slots' export records and the net ticks the engine delivered in that
    step (``ms.network`` before / after: the ``net_tick`` messages consumed), planted as hook records of the mirror
    they updated (the sender's slot) with ``mirror_tick`` = that step's frame tick; per decision tick the harness
    Observations of both players."""
    from bloonsim.live.memobs import memory_visibility
    from bloonsim.match.match import Match
    from bloonsim.match.observation import build_observation
    from bloonsim.trace.sim_export import SimExporter, install_dead_task_recorder

    m = Match.new(_config(), gd)
    ms = m.state
    ex = SimExporter(gd, dead=install_dead_task_recorder(m))
    header = ex.header_records(ms)
    vis = memory_visibility()
    rows, planted, harness, truth = [], {}, {}, {}
    since = {0: 0, 1: 0}
    for k in range(TICKS):
        _actions(m)
        before = {msg.seq: msg for msg in ms.network if msg.kind == "net_tick"}
        m.step()
        f = ms.tick - 1  # the recorder's frame tick (the step that produced the frame)
        left = {msg.seq for msg in ms.network}
        for seq, msg in before.items():
            if seq not in left:
                # alternate: attached to slot 0's frame of this tick, or to slot 1's frame of the tick before (the
                # record then waits for the mirror's frame of mirror_tick)
                key = (f, 0) if seq % 2 == 0 else (f - 1, 1)
                planted.setdefault(key, []).append(_nettick(msg.sender, f, msg.payload))
        rows.append((f, {s: ex.frame_records(ms, s) for s in (0, 1)}))
        if k % EVERY == EVERY - 1:
            for p in (0, 1):
                harness[(f, p)] = build_observation(ms, gd, p, vis, since[p])
                truth[(f, p)] = float(ms.players[1 - p].cash)
                since[p] = ms.tick
    return header, rows, planted, harness, truth


def _write(path: Path, header, rows, planted) -> Path:
    from bloonsim.trace.writer import TraceWriter

    with TraceWriter(path, header_extra={"match": {"index": 0, "local_slot": 0, "spectating": False,
                                                   "live_online": False, "source": "bloonsim"}}) as w:
        w.records(header)
        for s in (0, 1):
            w.record(F.R_SETUP, {"slot": s, "side": s, "game_mode": F.GAME_MODES.index("Assault"), "game_type": 1,
                                 "difficulty": 1, "map": "park", "rules": RULES, "towers": list(TOWERS),
                                 "powers": []})
        for f, recs in rows:
            for s in (0, 1):
                w.records(planted.get((f, s), []))
                w.records(recs[s])
    return path


@pytest.fixture(scope="module")
def export(run, tmp_path_factory):
    header, rows, planted, _h, _t = run
    return _write(tmp_path_factory.mktemp("netcash") / "v6_netcash.btrace", header, rows, planted)


def _importer(gd, local_slot, net_hook=True):
    from bloonsim.live.importer import Importer, LiveContext
    from bloonsim.trace.sim_export import SimExporter
    from bloonsim.trace.view import Names

    ex = SimExporter(gd)
    return Importer(LiveContext(gd=gd, config=_config(), names=Names(ex.tower_names, ex.power_names, 0, 1),
                                local_slot=local_slot, offset=0, rects=None, path_index_is_route=True,
                                net_hook=net_hook))


def _live(gd, path, local_slot):
    """The live Observations of our player ``local_slot`` at the decision ticks, from the exported file."""
    from bloonsim.live.importer import snapshots_of
    from bloonsim.live.memobs import build_observation_from_snapshot
    from bloonsim.trace.reader import Trace

    imp = _importer(gd, local_slot)
    out, since = {}, 0
    for k, snap in enumerate(snapshots_of(Trace.open(path).frames())):
        imp.update(snap)
        if k % EVERY == EVERY - 1:
            obs = build_observation_from_snapshot(snap, local_slot, since, importer=imp)
            out[snap.tick] = obs
            since = obs.tick
    return imp, out


def test_planted_schedule_matches_the_engine(run):
    """The planted records are the engine's net ticks: one per 2 s per sender, both mirrors."""
    _h, rows, planted, _harness, _t = run
    recs = [r for v in planted.values() for _t, r in v]
    per = {s: sorted(r["mirror_tick"] for r in recs if r["slot"] == s) for s in (0, 1)}
    assert len(per[0]) == len(per[1]) >= TICKS // 120 - 1
    assert all(b - a == 120 for s in (0, 1) for a, b in zip(per[s], per[s][1:]))


@pytest.mark.parametrize("me", [0, 1])
def test_live_opponent_cash_equals_the_harness(gd, run, export, me):
    """At every decision tick our (local) player's live ``opponent.cash`` / ``.income`` equal the harness
    Observation's: None before the first net tick, then the raw value of the last one; stale against the opponent's
    true cash on many ticks (their spending between net ticks)."""
    _h, _rows, _planted, harness, truth = run
    imp, live = _live(gd, export, me)
    assert len(live) == TICKS // EVERY
    stale = nones = 0
    for f, obs in live.items():
        eng = harness[(f, me)]
        assert obs.tick == eng.tick
        assert (obs.opponent.cash, obs.opponent.income) == (eng.opponent.cash, eng.opponent.income), (f, me)
        nones += obs.opponent.cash is None
        stale += obs.opponent.cash is not None and obs.opponent.cash != truth[(f, me)]
    assert 0 < nones < 25  # the first 2 s
    # the sim pays income in the tick it posts a net tick (both 2 s multiples), so the value goes stale by spending
    assert stale > 30
    assert imp.net_exact(1 - me) and imp.net_records[1 - me] >= 14 and imp.net_records[me] == 0


@pytest.mark.parametrize("latency_s", [0.0, 0.1])
@pytest.mark.parametrize("me", [0, 1])
def test_belief_interval_from_the_live_feed_equals_the_harness(gd, run, export, me, latency_s):
    """``OpponentBelief`` (decision code unchanged) fed the live Observations gives the harness belief's cash and
    income intervals and cash age at every decision tick (with a view latency too: the payouts the mirror already
    paid are not added a second time)."""
    from bloonsim.opponent.interval_belief import OpponentBelief

    _h, _rows, _planted, harness, _truth = run
    _imp, live = _live(gd, export, me)
    cfg = _config()
    side = cfg.map_sides[me]
    bl = OpponentBelief(gd, me, map_name=cfg.map_name, map_side=side, latency_s=latency_s)
    bh = OpponentBelief(gd, me, map_name=cfg.map_name, map_side=side, latency_s=latency_s)
    widened = 0
    for f in sorted(live):
        bl.update(live[f])
        bh.update(harness[(f, me)])
        assert bl.cash() == bh.cash(), (f, bl.cash(), bh.cash())
        assert bl.income() == bh.income(), f
        assert bl.cash_age_ticks() == bh.cash_age_ticks(), f
        c = bl.cash()
        widened += c.hi > c.lo
    assert widened > 0  # the measured cash aged across payouts on some ticks (the case the double count hit)


def test_gate_compares_the_opponent_cash_exactly(export):
    """``live.gate`` on the export: the observer whose opponent is a mirror with records (player 0) has
    ``opponent.cash`` / ``.income`` compared, 0 builder and 0 sim; the other observer (their view of our local slot,
    not in memory) stays documented; 0 builder overall."""
    from bloonsim.live.gate import run_gate

    seen = {"p0": 0}

    def on_tick(_t, imp, _ms):
        seen["p0"] += bool(imp.net_exact(1))

    rep = run_gate(export, every=EVERY, on_tick=on_tick)
    assert rep.round_end_flag and rep.first_sim_divergence is None, rep.format()
    assert rep.builder_mismatches == 0, rep.format()
    assert rep.net_records[0] == 0 and rep.net_records[1] >= 14  # slot 0 is local: its records are not a mirror's
    for name in ("opponent.cash", "opponent.income"):
        st = rep.fields.get(name)
        if st is None:
            continue
        assert (st.builder, st.sim) == (0, 0), (name, st)
        assert st.documented <= rep.observations // 2  # observer 1 only
    assert seen["p0"] > 1500


# ------------------------------------------------------------------------------------------------------------------
# v1-v5: the detected net tick's value
# ------------------------------------------------------------------------------------------------------------------
def _pframe(slot, tick, cash, income, timer):
    from bloonsim.trace.reader import Frame

    return Frame(slot=slot, tick=tick, frame={"slot": slot, "tick": tick, "clock": tick / 60.0},
                 player={"cash": cash, "income": income, "income_mult": 1.0, "lives": 150,
                         "income_timer": math.nan, "net_income_timer": timer, "global_cd": 0.0}, complete=True)


#: the mirror (slot 1) per frame: (cash, income, net income timer)
_MIRROR = [(650.0, 250.0, 5.9), (900.0, 250.0, 0.0),  # its own payout (timer wrapped): not a net tick
           (1000.0, 250.0, 0.1),  # an unexplained change: a net tick (1000, 250)
           (1250.0, 250.0, 0.0),  # payout: the synced value stays 1000
           (1250.0, 260.0, 0.1),  # income changed: a net tick (1250, 260)
           (1100.0, 260.0, 0.2)]  # spending (a net tick on the mirror): 1100


def test_v5_synced_value_is_the_detected_net_tick(gd):
    """Without records: ``opponent.cash`` / ``.income`` = the mirror's values in the frame of the last detected net
    tick (None before the first), not the mirror's later payouts; with ``net_hook`` (a v6 recorder) the detection is
    off and the values wait for a record."""
    from bloonsim.live.memstate import LiveSnapshot
    from bloonsim.match.config import VisibilityConfig
    from bloonsim.match.observation import build_observation

    want = [None, None, (1000.0, 250.0), (1000.0, 250.0), (1250.0, 260.0), (1100.0, 260.0)]
    for hook in (False, True):
        imp = _importer(gd, 0, net_hook=hook)
        for t, (c, i, tm) in enumerate(_MIRROR):
            imp.update(LiveSnapshot(tick=t, frames={0: _pframe(0, t, 650.0, 250.0, math.nan),
                                                    1: _pframe(1, t, c, i, tm)}, seq=t))
            o = build_observation(imp.ms, gd, 0, VisibilityConfig.memory(), 0).opponent
            got = None if o.cash is None else (o.cash, o.income)
            assert got == (None if hook else want[t]), (hook, t, got)
            assert imp.ms.players[1].cash == c  # the mirror's own value stays in the state (the fork base)
        assert imp.net_age(1) == (None if hook else 0)
