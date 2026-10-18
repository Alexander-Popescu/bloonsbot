"""Send queue: the sender tests its mirror, the receiver never refuses.  [fix-sends]

Binary (ES §8.1-8.2): ``CBloonSpawningScreen::SendBloons`` @0x1004b4bcc calls ``IsBloonSendQueueFull`` @0x100157302
(size(rm+0x48) >= 5) on its *mirror* of the target field (@0x1004b4c06), which got every earlier send at its
purchase (``SendBloonWave(sendNet=1)`` @0x1004b4da2); ``HandleSentBloonWave`` @0x1004dcf4e enqueues on the receiver
without a test (@0x1004dd1b3). In the sim's lockstep the mirror is the receiver's queue as it will be on arrival.

Real trace ``battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace`` (spectating), field 1: frame 1457 holds 5 waves,
the head a RedGroup1 with 1 Red left whose last spawn comes in the next tick; player 0's BlueGroup1 bought in that
tick is in the queue at frame 1459 (5 waves again). The old "queue + in flight" check refused it (``queue_full``).
Field 0 holds 6 waves in frame 3659 (the receiver does not refuse; the sender's mirror was ahead).
"""

from __future__ import annotations

import pytest

from tests.conftest import require_trace, trace_path

TRACE = "battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace"


def _queue(fr):
    return [w for w in fr.waves if w["queue"] == 0]


@pytest.fixture(scope="module")
def trace(game_data_root):
    path = require_trace(trace_path(TRACE))
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import trace_setup

    tr = Trace.open(path)
    frames: dict[tuple[int, int], object] = {}
    for fr in tr.frames():
        if fr.tick > 3675:
            break
        if (fr.slot == 1 and 1456 <= fr.tick <= 1459) or (fr.slot == 0 and 3655 <= fr.tick <= 3675):
            frames[(fr.slot, fr.tick)] = fr
    st = trace_setup(tr, load_game_data(game_data_root), fit_map=False)
    return frames, st, load_game_data(game_data_root, st.mode, st.ruleset)


def test_trace_receiver_queue_reaches_six(trace):
    """Frame 3659: a 6th wave arrives while the head (1 Green left) spawns its last bloon in the next tick."""
    F = trace[0]
    sizes = {t: len(_queue(F[(0, t)])) for t in range(3655, 3676)}
    assert [t for t, n in sizes.items() if n == 6] == [3659]
    assert _queue(F[(0, 3659)])[0]["count"] == 1 and sizes[3660] == 5


def test_trace_head_finishes_in_the_purchase_tick(trace):
    from bloonsim.trace.view import bloon_name

    F = trace[0]
    q = _queue(F[(1, 1457)])
    assert len(q) == 5 and bloon_name(q[0]["bloon_type"]) == "Red" and q[0]["count"] == 1
    assert len(_queue(F[(1, 1458)])) == 4
    q9 = _queue(F[(1, 1459)])
    assert len(q9) == 5 and bloon_name(q9[-1]["bloon_type"]) == "Blue" and q9[-1]["timer"] == pytest.approx(-0.1)


def _match(trace, **unk):
    """Field 1's queue as recorded in frame 1457 (the head's count and timer verbatim); player 0 buys a BlueGroup1."""
    from bloonsim.f32 import f32
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state
    from bloonsim.unknowns import UnknownsConfig

    F, st, gd = trace
    real = _queue(F[(1, 1457)])
    cfg = MatchConfig(map_name=st.map_name, loadouts=(Loadout(("DartMonkey",), ()), Loadout(("DartMonkey",), ())),
                      seed=0, map_sides=st.map_sides, mode=st.mode, ruleset=st.ruleset,
                      unknowns=UnknownsConfig(**unk))
    ms = build_state(Scenario(config=cfg, round=10, time_into_round=0.0, natural_waves="none",
                              players=(PlayerSpec(10_000, 0, 100), PlayerSpec(10_000, 0, 100)),
                              incoming_sends=((), ("RedGroup1",) + ("BlueGroup1",) * 4)), gd)
    head = ms.sides[1].spawner.send_queue[0]
    head.remaining_count, head.timer = int(real[0]["count"]), f32(real[0]["timer"])
    return Match.from_state(ms, gd)


def test_sim_accepts_the_send_against_the_mirror(trace):
    from bloonsim.match.actions import SendBloons

    m = _match(trace)
    m.submit(0, [SendBloons("BlueGroup1")])
    m.step()
    (res,) = [r for r in m.state.action_results if isinstance(r.action, SendBloons)]
    assert res.accepted
    m.step()
    real = _queue(trace[0][(1, 1459)])
    sim = m.state.sides[1].spawner.send_queue
    assert [(w.bloon, w.remaining_count) for w in sim] == [("Blue", 6)] * 5
    assert [w.timer for w in sim] == pytest.approx([w["timer"] for w in real], abs=1e-6)


@pytest.fixture(scope="module")
def zomg_frame():
    path = require_trace(trace_path(TRACE))
    from bloonsim.trace.reader import Trace

    for fr in Trace.open(path).frames(1):
        if fr.slot == 1 and fr.tick == 31349:
            return fr
    raise AssertionError("frame 31349 missing")


def test_trace_camo_regen_zomg_sends_spawn_plain_zomgs(zomg_frame):
    """[fix-sends] ES §8.1: field 1 queues ZOMGGroup1 waves with camo=1 regen=1 (player 0 kept the toggles on); the
    ZOMGs on the track carry neither Camo (0x800) nor Regen (0x400): MOAB-class StatusImmunity refuses them in
    AddStatusEffect (@0x100172b53). The sim accepts such sends at the base price (test_match_economy)."""
    from bloonsim.trace.view import bloon_name

    q = _queue(zomg_frame)
    assert q and all(bloon_name(w["bloon_type"]) == "ZOMG" and w["camo"] and w["regen"] for w in q)
    zomgs = [b for b in zomg_frame.bloons if not b["removed"] and bloon_name(b["type"]) == "ZOMG"]
    assert zomgs
    for b in zomgs:
        assert not {s["type"] for s in b["statuses"]} & {0x400, 0x800}


MINE = "battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace"


@pytest.fixture(scope="module")
def mine(game_data_root):
    """Mine trace field 0, frames 13723-13725: 5 waves (head a Rainbow with 1 bloon left); the regrow BlackGroup1 seen
    first in frame 13725 arrives in the tick where the Rainbow head spawns its last bloon."""
    path = require_trace(trace_path(MINE))
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import trace_setup

    tr = Trace.open(path)
    frames = {}
    for fr in tr.frames(0):
        if fr.tick > 13725:
            break
        if fr.slot == 0 and fr.tick >= 13723:
            frames[fr.tick] = fr
    st = trace_setup(tr, load_game_data(game_data_root), fit_map=False)
    return frames, st, load_game_data(game_data_root, st.mode, st.ruleset)


def test_mine_arrival_into_a_full_queue_whose_head_finishes(mine):
    """[fix-sends] The receiver enqueues without a test (HandleSentBloonWave @0x1004dd1b3 -> SendBloonWave
    @0x1001567ae): the arrival joins the back while the head's last spawn removes it in the same tick (frame 13725:
    5 waves, the new one last at -Interval, the promoted head not ticked yet). The old receiver cap dropped it."""
    from bloonsim.f32 import f32
    from bloonsim.match.actions import SendBloons
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state
    from bloonsim.trace.inputs import _find_send
    from bloonsim.trace.view import bloon_name

    F, st, gd = mine
    q0 = _queue(F[13723])
    assert len(q0) == 5 and q0[0]["count"] == 1 and len(_queue(F[13724])) == 5
    real = _queue(F[13725])
    new = real[-1]
    assert len(real) == 5 and new["ptr"] not in {w["ptr"] for w in q0}
    names = [_find_send(gd, bloon_name(w["bloon_type"]), w["count"], w["raw_interval"]) for w in q0]
    send = _find_send(gd, bloon_name(new["bloon_type"]), new["count"], new["raw_interval"])
    los = tuple(Loadout(tuple(st.towers[i]), tuple(st.powers[i])) for i in (0, 1))
    cfg = MatchConfig(map_name=st.map_name, loadouts=los, seed=0, map_sides=st.map_sides, mode=st.mode,
                      ruleset=st.ruleset, spectator=True, lottery_tower=st.lottery_tower)
    ms = build_state(Scenario(config=cfg, round=30, time_into_round=0.0, natural_waves="none",
                              players=(PlayerSpec(100_000, 0, 100), PlayerSpec(100_000, 0, 100)),
                              incoming_sends=(tuple(names), ())), gd)
    for w, rw in zip(ms.sides[0].spawner.send_queue, q0):
        w.camo, w.regrow = bool(rw["camo"]), bool(rw["regen"])
    head = ms.sides[0].spawner.send_queue[0]
    head.remaining_count, head.timer = 1, f32(q0[0]["timer"])
    m = Match.from_state(ms, gd)
    m.submit(1, [SendBloons(send, camo=bool(new["camo"]), regrow=bool(new["regen"]))])
    m.step()  # frame 13724: purchase (message in flight)
    assert len(m.state.sides[0].spawner.send_queue) == 5
    m.step()  # frame 13725: arrival + the head's last spawn
    sim = m.state.sides[0].spawner.send_queue
    assert [(w.bloon, w.remaining_count, w.regrow) for w in sim] == \
        [(bloon_name(w["bloon_type"]), w["count"], bool(w["regen"])) for w in real]
    assert [w.timer for w in sim] == pytest.approx([w["timer"] for w in real], abs=1e-6)


def test_old_check_refused_it(trace):
    from bloonsim.match.actions import RejectReason, SendBloons

    m = _match(trace, sender_queue_check="queue_plus_in_flight")
    m.submit(0, [SendBloons("BlueGroup1")])
    m.step()
    (res,) = [r for r in m.state.action_results if isinstance(r.action, SendBloons)]
    assert res.reason is RejectReason.QUEUE_FULL
