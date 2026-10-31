"""M6 (docs/review/REVIEW_CORRECTNESS_2026-10-19.md; 2026-10-31): an ``Observation.own_field_sends`` head whose first
tick is unknown (-1: the wave spawns under an interval spawn modifier, Crowded Bloons / Jam Packed, Arena powers).

The reaction policy asserted it away while the target was Boosts Only; the pro yardstick hit the assertion twice on
2026-10-31 (``(-1, 'LeadGroup1', 'Lead', 2, 4, False)``, ``(-1, 'YellowGroup1', 'Yellow', 1, 5, False)``).
Checked: ``reactions.IntervalHeads`` (new once, first tick = the tick before the observation that first lists it, a
known first tick kept, the finished-wave entry not new a second time), the reaction policy, the rush detector and the
verdict cache's wave counter on such heads, and a known-tick head read exactly as before.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.needs_game_data

HEAD = ("LeadGroup1", "Lead", 4)


class _Obs:
    """The Observation fields the readers use."""

    def __init__(self, tick, sends, rnd=12):
        self.tick = tick
        self.round = rnd
        self.own_field_sends = tuple(sends)
        self.opponent_board = SimpleNamespace(towers=())
        self.action_results = ()
        self.me = SimpleNamespace(lives=150)


def _ivl(spawned, bs=HEAD):
    return (-1, bs[0], bs[1], spawned, bs[2], False)


def test_the_builder_lists_an_off_recurrence_head_with_first_tick_minus_one(gd):
    # the case the readers must handle: a head whose (remaining, timer) is not on the fresh-wave recurrence
    from bloonsim.match.observation import own_field_sends, sent_step

    d = gd.send("LeadGroup1")
    step = sent_step(int(d.quantity), float(d.interval))
    out = own_field_sends(gd, 500, 499, [], ("LeadGroup1", int(d.quantity) - 2, step, 0.0123456))
    assert out == ((-1, "LeadGroup1", "Lead", 2, int(d.quantity), False),)


def test_interval_head_new_once_with_the_observation_tick_estimate(gd):
    from bloonsim.decision.reactions import IntervalHeads

    h = IntervalHeads(gd)
    assert h.entries(_Obs(100, [_ivl(1)])) == ((99, "LeadGroup1", "Lead", 1, 4, True),)
    # the same wave spawning on: not new again, the estimate kept
    assert h.entries(_Obs(101, [_ivl(1)])) == ((99, "LeadGroup1", "Lead", 1, 4, False),)
    assert h.entries(_Obs(130, [_ivl(3)])) == ((99, "LeadGroup1", "Lead", 3, 4, False),)
    # the wave done, a head-less observation, then the next wave of the same bloonset: new
    assert h.entries(_Obs(140, [])) == ()
    assert h.entries(_Obs(150, [_ivl(1)])) == ((149, "LeadGroup1", "Lead", 1, 4, True),)
    # another bloonset straight after (no head-less observation between): new too
    y = ("YellowGroup1", "Yellow", 5)
    assert h.entries(_Obs(151, [_ivl(1, y)])) == ((150, "YellowGroup1", "Yellow", 1, 5, True),)
    # spawned dropped within one bloonset: a new wave
    assert h.entries(_Obs(152, [_ivl(4, y)]))[0][5] is False
    assert h.entries(_Obs(153, [_ivl(1, y)])) == ((152, "YellowGroup1", "Yellow", 1, 5, True),)


def test_known_tick_entries_pass_unchanged(gd):
    from bloonsim.decision.reactions import IntervalHeads

    h = IntervalHeads(gd)
    sends = ((80, "PinkGroup1", "Pink", 1, 1, True), (95, "LeadGroup1", "Lead", 1, 4, True))
    o = _Obs(100, sends)
    assert h.entries(o) is o.own_field_sends  # the observation's own tuple: no copy, no change
    # a modifier arrives while the wave spawns: its timer leaves the recurrence, the known first tick is kept
    assert h.entries(_Obs(101, [_ivl(2)])) == ((95, "LeadGroup1", "Lead", 2, 4, False),)


def test_finished_interval_wave_not_new_a_second_time(gd):
    from bloonsim.decision.reactions import IntervalHeads
    from bloonsim.match.observation import sent_first_delay, sent_start, sent_step

    d = gd.send("LeadGroup1")
    delay = sent_first_delay(sent_step(int(d.quantity), float(d.interval)), sent_start(float(d.interval)))
    h = IntervalHeads(gd)
    assert h.entries(_Obs(100, [_ivl(1)]))[0][5] is True
    assert h.entries(_Obs(103, [])) == ()
    # the finished-wave path lists it at its first spawn recomputed without the modifier (<= 99 + delay): not new
    late = (99 + delay, "LeadGroup1", "Lead", 4, 4, True)
    assert h.entries(_Obs(100 + delay, [late])) == ((99 + delay, "LeadGroup1", "Lead", 4, 4, False),)
    # only once: another finished entry of the bloonset is new
    again = (99 + delay, "LeadGroup1", "Lead", 4, 4, True)
    o = _Obs(101 + delay, [again])
    assert h.entries(o) is o.own_field_sends
    # past the bound the record is gone
    h2 = IntervalHeads(gd)
    h2.entries(_Obs(100, [_ivl(1)]))
    h2.entries(_Obs(101 + delay, []))
    o2 = _Obs(102 + delay, [(100 + delay, "LeadGroup1", "Lead", 4, 4, True)])
    assert h2.entries(o2) is o2.own_field_sends


def test_reaction_policy_reads_an_interval_head_once(gd):
    from bloonsim.decision.reactions import ReactionPolicy, send_rbe

    pol = ReactionPolicy(gd, 0)
    pol.observe(_Obs(200, [(-1, "LeadGroup1", "Lead", 2, 4, False)]))  # an AssertionError before 2026-10-31
    pol.observe(_Obs(201, [(-1, "LeadGroup1", "Lead", 2, 4, False)]))
    pol.observe(_Obs(240, [(-1, "LeadGroup1", "Lead", 3, 4, False)]))
    rbe = send_rbe(gd, "LeadGroup1")
    assert pol._pending == [(rbe, "LeadGroup1")]
    assert pol.seen == [(200, "Lead")] and pol.stream == [(199, "LeadGroup1")]
    v = pol.live_view(_Obs(246, [(-1, "LeadGroup1", "Lead", 3, 4, False)]))
    assert list(v.started) == [rbe] and list(v.names) == ["LeadGroup1"]
    # a fork copy carries the tracking (the same wave is not new in it either)
    cp = pol.fork_copy()
    cp.observe(_Obs(250, [(-1, "LeadGroup1", "Lead", 3, 4, False)]))
    assert cp._pending == []


def test_reaction_policy_known_tick_head_unchanged(gd):
    # pin: a known-tick wave is read exactly as before the M6 change
    from bloonsim.decision.reactions import ReactionPolicy, send_rbe

    pol = ReactionPolicy(gd, 0)
    pol.observe(_Obs(200, [(180, "PinkGroup1", "Pink", 1, 1, True), (195, "LeadGroup1", "Lead", 1, 4, True)]))
    pol.observe(_Obs(201, [(195, "LeadGroup1", "Lead", 1, 4, False)]))
    assert pol._pending == [(send_rbe(gd, "PinkGroup1"), "PinkGroup1"), (send_rbe(gd, "LeadGroup1"), "LeadGroup1")]
    assert pol.seen == [(200, "Pink"), (200, "Lead")]
    assert pol.stream == [(180, "PinkGroup1"), (195, "LeadGroup1")]


def test_rush_detector_clusters_an_interval_head_once(gd):
    from bloonsim.decision.reactions import RushDetector

    det = RushDetector(gd, mode="any")
    det.observe(_Obs(300, [_ivl(1)]))
    det.observe(_Obs(301, [_ivl(1)]))
    det.observe(_Obs(330, [_ivl(2)]))
    assert [(c[0], c[2]) for c in det.cluster] == [(299, "LeadGroup1")]
    ev = det.take(330)
    assert ev is not None and ev.reason == "any" and ev.first_tick == 299 and ev.waves == ("LeadGroup1",)


def test_verdict_cache_counts_an_interval_head_once(gd):
    from bloonsim.decision.verdicts import VerdictCache

    vc = VerdictCache(gd)
    for t, s in ((400, 1), (401, 1), (420, 2)):
        vc.observe(_Obs(t, [_ivl(s)]))
    assert vc.waves_seen == 1


# ---- the other readers (branch dec-interval-readers, 2026-10-31): each owns an IntervalHeads ----

KNOWN = (((1000, "PinkGroup1", "Pink", 1, 1, True), (1001, "LeadGroup1", "Lead", 1, 4, True)),
         ((1001, "LeadGroup1", "Lead", 2, 4, False),),
         ((1001, "LeadGroup1", "Lead", 3, 4, False),))
INTERVAL = ((_ivl(1),), (_ivl(1),), (_ivl(3),))
TICKS = (1002, 1003, 1300)  # the last one is past the 8 s recency window of a -1 first tick, not of the estimate


def _full(tick, sends):
    """An observation with every field the ledger, the feature vector, the decision log and the player read."""
    o = _Obs(tick, sends)
    pv = SimpleNamespace(cash=0.0, income=250.0, lives=150, powers=())
    o.me, o.opponent = pv, SimpleNamespace(cash=None, income=None, lives=None, powers=())
    o.my_board = SimpleNamespace(towers=(), incoming_sends=(), bloons=())
    o.opponent_board = SimpleNamespace(towers=(), incoming_sends=())
    o.round_phase, o.next_round_in, o.next_income_in = "ROUND", 10.0, 3.0
    o.player, o.events, o.match_over = 0, (), False
    return o


@pytest.mark.parametrize("seq,waves", [(INTERVAL, 1), (KNOWN, 2)])
def test_ledger_belief_records_an_interval_wave_once(gd, seq, waves):
    from bloonsim.decision.opponent import OpponentModel

    m = OpponentModel(gd, 0)
    costs = []
    for t, s in zip(TICKS, seq):
        m.update(_full(t, s))
        costs.append(m.send_spend)
    assert m.sends_seen == waves
    assert costs[0] > 0 and costs[0] == costs[-1]  # priced at the first observation only


def _player(gd):
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.decision.reactions import RushDetector

    class _Model:
        last_tick = 0

        def update(self, obs):
            self.last_tick = int(obs.tick)

        def cash_hi(self, margin, abs_margin):
            return 1234.0 + self.last_tick

    p = SearchPlayer(preset("default"), gd=gd)
    p.info = SimpleNamespace(player=0, map_name="park")
    p._ingest = lambda obs: None
    p.model, p.rush, p.reactions, p.verdicts = _Model(), RushDetector(gd, mode="any"), None, None
    p._next_think = 10 ** 9  # observe only: no decision
    return p


@pytest.mark.parametrize("seq", [INTERVAL, KNOWN])
def test_player_pre_wave_snapshot_once_and_features_keep_the_wave(gd, seq):
    from bloonsim.decision.features import STATE_FEATURE_NAMES, state_features

    p = _player(gd)
    snaps, obs = [], None
    for t, s in zip(TICKS, seq):
        obs = _full(t, s)
        p._act(obs)
        snaps.append(p._pre_wave)
        p._pre_wave = None  # as _rush_event takes it
        if seq is KNOWN:
            assert p.field_sends is obs.own_field_sends  # the observation's own tuple
    assert snaps == [(1002, 1234.0, -1), None, None]
    # the margin state's recency filter reads the player's entries: the interval wave is still recent at 1300
    v = dict(zip(STATE_FEATURE_NAMES, state_features(obs, None, sends=p.field_sends).tolist()))
    assert v["seen_waves_n"] == pytest.approx(0.1)
    if seq is KNOWN:  # pin: the observation's own entries give the same vector
        assert state_features(obs, None, sends=p.field_sends).tobytes() == state_features(obs, None).tobytes()
    else:  # the raw -1 head falls out of the window
        assert dict(zip(STATE_FEATURE_NAMES, state_features(obs, None).tolist()))["seen_waves_n"] == 0.0


@pytest.mark.parametrize("seq", [INTERVAL, KNOWN])
def test_decision_log_recency_keeps_an_interval_wave(gd, seq):
    from bloonsim.decision.config import preset
    from bloonsim.decision.declog import DecisionLogger, MemorySink

    lg = DecisionLogger(MemorySink(), preset("default"), gd=gd)
    p = SimpleNamespace(_spend_tick=None, _next_think=-1, cfg=SimpleNamespace(think_every_ticks=6), thinks=[],
                        kill_curve=[], rush_events=[], orders=[])
    rows = []
    for t, s in zip(TICKS, seq):
        obs = _full(t, s)
        lg._decision(p, obs, [], 0.0)  # not a decision: no record, the entries are read
        rows.append(lg._state(p, obs)["own_field_sends"])
    if seq is KNOWN:
        assert rows[-1] == [list(e) for e in KNOWN[-1]]
    else:
        assert rows == [[[1001, "LeadGroup1", "Lead", 1, 4, True]], [[1001, "LeadGroup1", "Lead", 1, 4, False]],
                        [[1001, "LeadGroup1", "Lead", 3, 4, False]]]


@pytest.mark.parametrize("seq,want", [(INTERVAL, [(1001, "LeadGroup1")]),
                                      (KNOWN, [(1000, "PinkGroup1"), (1001, "LeadGroup1")])])
def test_live_loop_logs_an_interval_wave_once(gd, seq, want):
    import time

    from bloonsim.live.loop import LiveLoop

    feed = SimpleNamespace(importer=SimpleNamespace(gd=gd), clock=time.monotonic, speed=1.0)
    loop = LiveLoop(feed, SimpleNamespace(), realtime=False, think_mode="inline")
    loop._idle.clear()  # a decision running: the frames are only read (no dispatch)
    for t, s in zip(TICKS, seq):
        loop.on_frame(SimpleNamespace(observation=_Obs(t, s), t_capture_start=0.0, t_built=0.0))
    assert loop.sends_seen == len(want)
    assert loop._pending_send is not None and loop._pending_send["waves"] == want
    assert loop._pending_send["tick"] == 1002
