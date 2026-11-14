"""[a0] Training trace btdb_20261017_163257 (park, Training + Defense/Practice, offline, slot 0 authoritative): the
first non-Sandbox, non-spectator economy and round-timer evidence (docs/ground_truth/PHASE_A_PLAN_2026-10-19.md §2.1,
§4.2 item 6; ROADMAP A0, A2 partial, first A5 evidence).

* Diff (``bloonsim.trace.diff``, the sim with the game's timer list) with the CPU side ignored (``s1:player``,
  ``s1:round``, ``s1:bloons``: its controller runs from frame 1 and Defense gives it no rounds, which the sim does not
  model): slot 0's cash, income, income timer and lives match on every compared frame (552-2369, through the 5 income
  payouts and the Tack purchase), and its round-start timers match exactly from 552 to 2069 (``(1, 6.0)`` to round 1
  at 911, then the fail-safe ``(2, 22.675)``). The first divergence is the ``(2, 2.0)`` timer at 2070: the
  both-complete branch, reached because the Practice guest side counts as complete, which the sim cannot reproduce
  without a Defense mode.
* The recorded timers themselves against ES §2.4: the fail-safe ``window + 10 + r`` added in the round-1 start frame
  (911), the +2.0 s timer at 2070 starting round 2 at 2191 (2070 + 121 float32 updates), and the timer list at the
  round-2 start (2191: the non-due fail-safe still listed, advanced, beside the new round-3 fail-safe; 2192: gone).
"""

from __future__ import annotations

import pytest

from bloonsim.constants import FAILSAFE_EXTRA_S, NEXT_ROUND_BOTH_COMPLETE_HOST_LAST_S
from bloonsim.f32 import f32
from bloonsim.trace.reader import Trace
from tests.trace_real._traces import needs_trace, path_of

NAME = "training_park_practice"
pytestmark = needs_trace(NAME)
TRACE = path_of(NAME)
CPU_SIDE = ("s1:player", "s1:round", "s1:bloons")


@pytest.fixture(scope="module")
def frames0():
    return {fr.tick: fr for fr in Trace.open(TRACE).frames(0)}


def _timers(fr) -> list[tuple[int, float, float]]:
    return [(int(t["round"]), float(t["threshold"]), float(t["elapsed"])) for t in fr.timers]


@pytest.mark.needs_game_data
def test_slot0_economy_and_timers_match_until_the_practice_timer():
    from bloonsim.trace import diff as D

    args = [str(TRACE), "--scan"] + [x for p in CPU_SIDE for x in ("--ignore", p)]
    rep = D.run(args)
    assert rep.offset == 552 and rep.last_tick == 2369 and rep.frames_compared == 3636, rep.format()
    note = next(n for n in rep.notes if n.startswith("battles layer compared:"))
    assert "timers" in note.split(";")[0] and "player.income_timer" in note.split(";")[0]
    assert "slot 1 not compared: player.cash" in note
    # first divergence: the Practice-only +2.0 s timer
    assert rep.diverged and (rep.tick, rep.slot) == (2070, 0), rep.format()
    assert rep.first.path == "timers[0].threshold" and rep.first.real == 2.0, rep.format()
    # nothing on slot 0 before it; slot 0's player fields never differ (cash, income, income timer, lives)
    assert min(e.tick for e in rep.scan.values()) == 2070, rep.format()
    assert not [k for k in rep.scan if k[1].startswith("player")], rep.format()
    assert not [k for k in rep.scan if k[0] == 1], rep.format()


def test_five_income_payouts_in_the_compared_region(frames0):
    """A2 partial: the compared region (552-2369) holds 5 payouts of the 75 income, 6 s apart (income timer wraps)."""
    ticks = sorted(t for t in frames0 if t >= 552)
    wraps = [t for a, t in zip(ticks, ticks[1:])
             if float(frames0[t].player["income_timer"]) < float(frames0[a].player["income_timer"])]
    assert len(wraps) >= 5
    assert all(b - a == 360 for a, b in zip(wraps, wraps[1:]))
    assert {float(frames0[t].player["income"]) for t in ticks} == {75.0}


def test_recorded_round_timers_follow_es_2_4(frames0):
    # StartGame's round-1 timer, InitialRoundDelay 6 s, advanced from the player's start (frame 552)
    assert _timers(frames0[551]) == [(1, 6.0, 0.0)]
    assert _timers(frames0[910])[0][:2] == (1, 6.0)
    # round 1 starts at 911: the fired timer is gone, the fail-safe window + 10 + r is added (not yet advanced)
    r1 = frames0[911]
    assert r1.round["round"] == 1 and frames0[910].round["round"] == 0
    window = float(r1.round["window"])
    assert _timers(r1) == [(2, f32(f32(window + FAILSAFE_EXTRA_S) + 1.0), 0.0)]
    assert _timers(r1)[0][1] == pytest.approx(22.675, abs=1e-3)
    # +2.0 s (host completes, guest already complete) appended at 2070 after the fail-safe: AddTimer keeps it (less
    # time left than the fail-safe's 22.675 - 19.317)
    assert _timers(frames0[2069]) == [(2, 22.67498779296875, _timers(frames0[2069])[0][2])]
    t2070 = _timers(frames0[2070])
    assert [x[:2] for x in t2070] == [(2, 22.67498779296875), (2, NEXT_ROUND_BOTH_COMPLETE_HOST_LAST_S)]
    assert t2070[1][2] == 0.0
    # it fires on its 121st float32 update: round 2 starts at 2191
    assert frames0[2190].round["round"] == 1 and frames0[2191].round["round"] == 2
    assert _timers(frames0[2190])[1][2] < 2.0


def test_round_start_frame_keeps_the_stale_timer_one_tick(frames0):
    """UpdateRoundStartTimer @0x1004cc506 (match.rounds, round_timer_list "game"): in the round-2 start frame the
    fired +2.0 s timer is gone, the non-due fail-safe for round 2 is still listed (advanced by that tick's dt) and the
    round-3 fail-safe is appended unadvanced; in the next frame the stale timer is erased."""
    t2191 = _timers(frames0[2191])
    window2 = float(frames0[2191].round["window"])
    assert [x[0] for x in t2191] == [2, 3]
    assert t2191[0][1] == 22.67498779296875 and t2191[0][2] > _timers(frames0[2190])[0][2]
    assert t2191[1] == (3, f32(f32(window2 + FAILSAFE_EXTRA_S) + 2.0), 0.0)
    assert [x[0] for x in _timers(frames0[2192])] == [3]
